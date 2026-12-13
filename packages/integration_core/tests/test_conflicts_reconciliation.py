from datetime import datetime, timedelta, timezone

from integration_core import ConflictPolicy, ReconciliationLedger, content_hash
from integration_core.sync import resolve_conflicts

F = ["name", "phone"]
BASE = {"name": "Ann", "phone": "1"}


def decide(source, target, policy=ConflictPolicy.MANUAL, baseline=BASE, **kw):
    return resolve_conflicts(source=source, target=target, fields=F, baseline=baseline, policy=policy, **kw)


def test_new_target_record_is_written():
    assert decide({"name": "A"}, None).action == "write"


def test_source_only_change_is_written_and_target_only_change_preserved():
    d = decide({"name": "Ann B", "phone": "1"}, {"name": "Ann", "phone": "2"})
    assert d.action == "write" and d.payload == {"name": "Ann B", "phone": "2"} and not d.conflicts


def test_identical_target_is_skipped():
    assert decide({"name": "Ann", "phone": "1"}, {"name": "Ann", "phone": "1"}).action == "skip"


def test_both_changed_manual_never_overwrites():
    d = decide({"name": "Ann", "phone": "3"}, {"name": "Ann", "phone": "2"})
    assert d.action == "manual" and [c.field for c in d.conflicts] == ["phone"]
    assert d.conflicts[0].baseline_value == "1"


def test_source_and_target_wins():
    s, t = {"name": "Ann", "phone": "3"}, {"name": "Ann", "phone": "2"}
    assert decide(s, t, ConflictPolicy.SOURCE_WINS).payload["phone"] == "3"
    d = decide(s, t, ConflictPolicy.TARGET_WINS)
    assert d.action == "skip" and d.payload["phone"] == "2"


def test_newest_wins_requires_timestamps():
    s, t = {"name": "Ann", "phone": "3"}, {"name": "Ann", "phone": "2"}
    now = datetime.now(timezone.utc)
    assert decide(s, t, ConflictPolicy.NEWEST_WINS, source_updated_at=now,
                  target_updated_at=now - timedelta(hours=1)).payload["phone"] == "3"
    assert decide(s, t, ConflictPolicy.NEWEST_WINS, source_updated_at=now - timedelta(hours=1),
                  target_updated_at=now).action == "skip"
    assert decide(s, t, ConflictPolicy.NEWEST_WINS).action == "manual"     # no trustworthy timestamps


def test_per_field_policy_overrides_default():
    s, t = {"name": "Bob", "phone": "3"}, {"name": "Rob", "phone": "2"}
    d = decide(s, t, ConflictPolicy.MANUAL, field_policies={"name": ConflictPolicy.SOURCE_WINS,
                                                             "phone": ConflictPolicy.TARGET_WINS})
    assert d.action == "write" and d.payload == {"name": "Bob", "phone": "2"}
    assert d.policy_applied == {"name": "source_wins", "phone": "target_wins"}


def test_reconciliation_balanced_and_discrepancies():
    led = ReconciliationLedger("job", source_total=3)
    for i, s in enumerate(["created", "updated", "quarantined"]):
        led.record(str(i), s)
    good = {"a": 1}
    led.verify_target("0", content_hash(good), good, content_hash(good))
    r = led.finish()
    assert r.balanced and r.accounted == 3 and r.target_matched == 1

    led = ReconciliationLedger("job", source_total=3)
    led.record("0", "created")
    led.verify_target("0", content_hash(good), None, None)                 # missing in target
    led.verify_target("1", content_hash(good), {"a": 2}, content_hash({"a": 2}))  # mismatch
    r = led.finish()
    kinds = sorted(d.kind for d in r.discrepancies)
    assert not r.balanced and kinds == ["content_mismatch", "missing_in_target", "unaccounted"]


def test_reconciliation_csv_neutralises_formulas():
    led = ReconciliationLedger("job", source_total=1)
    led.record("=HYPERLINK(1)", "created")
    led.verify_target("x", "h1", {"a": 1}, "h2")
    csv = led.finish().to_csv()
    assert "\n=" not in csv and ",=" not in csv
