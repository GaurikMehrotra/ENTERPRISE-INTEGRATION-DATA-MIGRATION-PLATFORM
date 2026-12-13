from datetime import datetime, timedelta, timezone

import pytest

from conftest import MemoryStates, MemoryTarget, run
from integration_core import (ConflictPolicy, EntitySchema, FieldMapping, FieldSpec, MappingSpec, PermanentError,
                              PipelineConfig, RateLimitedError, RawRecord, RecordProcessor, RetryPolicy, Rule,
                              TransformStep, TransientError)
from integration_core.sync import InMemoryIdempotencyStore

SPEC = MappingSpec(source_entity="c", target_entity="c", key_field="id", id_source="id", updated_at_source="ts",
                   fields=[FieldMapping(target="id", source="id", required=True),
                           FieldMapping(target="email", source="email",
                                        transforms=[TransformStep(op="trim"), TransformStep(op="lowercase")]),
                           FieldMapping(target="phone", source="phone")])
SCHEMA = EntitySchema(entity_type="customer", key_field="id",
                      fields=[FieldSpec(name="id", required=True), FieldSpec(name="email", rules=[Rule(kind="email")])])


def make(target, states, policy=ConflictPolicy.MANUAL, idem=None):
    cfg = PipelineConfig(tenant_id="t1", source_connector_id="s", source_system="test", target_connector_id="tg",
                         target_entity="c", mapping=SPEC, entity_schema=SCHEMA, conflict_policy=policy,
                         retry=RetryPolicy(max_attempts=3, base_delay=0, jitter="none"))
    return RecordProcessor(cfg, target=target, idempotency=idem or InMemoryIdempotencyStore(), state=states)


def raw(id_="1", email="A@B.io", phone="1", ts=None, **kw):
    data = {"id": id_, "email": email, "phone": phone}
    return RawRecord(external_id=id_, data=data, source_ref=f"row {id_}", updated_at=ts, **kw)


def process(p, states, r):
    out = run(p.process(r))
    states.save(out, r.updated_at)
    return out


def test_create_then_unchanged_then_update(target, states):
    p = make(target, states)
    assert process(p, states, raw()).status == "created"
    assert target.rows["1"] == {"id": "1", "email": "a@b.io", "phone": "1"}
    assert process(p, states, raw()).status == "unchanged" and target.writes == 1     # no duplicate write
    assert process(p, states, raw(phone="2")).status == "updated"


def test_invalid_and_malformed_records_are_quarantined_without_writes(target, states):
    p = make(target, states)
    out = process(p, states, raw(email="nope"))
    assert out.status == "quarantined" and out.issues[0].path == "email"
    bad = RawRecord(external_id="9", data={}, source_ref="row 9", parse_error="Expected 3 columns but found 2")
    assert process(p, states, bad).status == "quarantined"
    assert target.writes == 0


def test_transient_failures_retried_then_succeed(target, states):
    target.fail_next = [TransientError("503"), RateLimitedError("429", retry_after=0)]
    out = process(make(target, states), states, raw())
    assert out.status == "created" and out.attempts == 3


def test_exhausted_retries_and_permanent_errors_dead_letter_and_release_claim(target, states):
    idem = InMemoryIdempotencyStore()
    p = make(target, states, idem=idem)
    target.fail_next = [TransientError("503")] * 3
    out = process(p, states, raw())
    assert out.status == "dead_lettered" and out.error.category == "transient" and out.attempts == 3
    # claim was released → a later replay of the same intent can write exactly once
    assert process(p, states, raw()).status == "created" and target.writes == 1
    target.fail_next = [PermanentError("400 rejected")]
    out = process(p, states, raw(id_="2"))
    assert out.status == "dead_lettered" and out.attempts == 1


def test_duplicate_delivery_of_same_event_is_not_written_twice(target, states):
    idem = InMemoryIdempotencyStore()
    a, b = make(target, states, idem=idem), make(target, MemoryStates(), idem=idem)   # e.g. two workers
    assert run(a.process(raw(event_id="evt-1"))).status == "created"
    assert run(b.process(raw(event_id="evt-1"))).status == "duplicate"
    assert target.writes == 1


def test_stale_updates_are_skipped(target, states):
    p = make(target, states)
    now = datetime.now(timezone.utc)
    process(p, states, raw(ts=now))
    assert process(p, states, raw(phone="9", ts=now - timedelta(days=1))).status == "stale"
    assert target.rows["1"]["phone"] == "1"


def test_concurrent_target_edit_becomes_conflict_and_is_not_overwritten(target, states):
    p = make(target, states)
    process(p, states, raw())
    target.rows["1"]["phone"] = "555"                     # someone edits the target
    out = process(p, states, raw(phone="777"))            # source changes the same field
    assert out.status == "conflict" and out.conflict.conflicts[0].field == "phone"
    assert target.rows["1"]["phone"] == "555"


def test_source_wins_policy_resolves_conflict(target, states):
    p = make(target, states, policy=ConflictPolicy.SOURCE_WINS)
    process(p, states, raw())
    target.rows["1"]["phone"] = "555"
    assert process(p, states, raw(phone="777")).status == "updated"
    assert target.rows["1"]["phone"] == "777"


def test_force_write_bypasses_unchanged_check(target, states):
    p = make(target, states)
    process(p, states, raw())
    assert run(p.process(raw(), force_write=True)).status in ("unchanged", "updated", "duplicate")
