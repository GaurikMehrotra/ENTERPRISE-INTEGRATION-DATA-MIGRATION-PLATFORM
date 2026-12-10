"""Job execution: batches, checkpoints, retries, quarantine, DLQ, conflicts, cursors.

Crash safety: each batch's results, record states, DLQ/quarantine/conflict rows, job stats
and the batch checkpoint (``cursor_after``) commit in ONE transaction. A worker that dies
mid-batch loses only uncommitted work; the task lease expires, another worker resumes from
the last committed checkpoint, and idempotency keys + record states prevent duplicate writes.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator

from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from integration_core import IntegrationError, classify_exception
from integration_core.connectors import RawRecord, SourcePage
from integration_core.connectors.builtin import WebhookSourceConnector
from integration_core.errors import ErrorCategory
from integration_core.sync import BatchStats, ConflictPolicy, Cursor, RetryPolicy
from integration_core.sync.pipeline import PipelineConfig, RecordOutcome, RecordProcessor, RecordState
from integration_core.sync.retry import AttemptRecord
from integration_core.webhooks import WebhookEvent

from .. import models as m
from ..audit import audit
from ..config import get_settings
from ..db import org_session
from ..metrics import JOBS, RETRIES, PrometheusMetricsHook
from . import queue
from .connectors import OpEventCollector, open_connector
from .jobs import TERMINAL, replay_policy
from .mappings import engine, to_entity_schema

log = logging.getLogger("eip.runner")

SUCCESS = {"created", "updated", "unchanged", "duplicate", "stale"}
STAT_FIELD = {"created": "created", "updated": "updated", "unchanged": "unchanged", "duplicate": "duplicates",
              "stale": "stale", "quarantined": "quarantined", "dead_lettered": "dead_lettered", "conflict": "conflicts"}


@dataclass
class TaskResult:
    retry_in: float | None = None
    error: str | None = None


class DbIdempotencyStore:
    """Durable idempotency keys; each call commits immediately in its own transaction."""

    STALE_AFTER = timedelta(minutes=5)

    def __init__(self, org_id: uuid.UUID) -> None:
        self.org_id = org_id

    async def claim(self, key: str) -> bool:
        async with org_session(self.org_id) as db:
            res = await db.execute(insert(m.IdempotencyRecord).values(org_id=self.org_id, key=key, status="in_progress")
                                   .on_conflict_do_nothing(index_elements=["org_id", "key"])
                                   .returning(m.IdempotencyRecord.id))
            if res.first() is not None:
                await db.commit()
                return True
            # Take over a key abandoned by a crashed worker; the target-side Idempotency-Key
            # header still prevents a duplicate write if the original request did land.
            taken = await db.execute(update(m.IdempotencyRecord)
                                     .where(m.IdempotencyRecord.org_id == self.org_id, m.IdempotencyRecord.key == key,
                                            m.IdempotencyRecord.status == "in_progress",
                                            m.IdempotencyRecord.updated_at < datetime.now(timezone.utc) - self.STALE_AFTER)
                                     .values(updated_at=datetime.now(timezone.utc)).returning(m.IdempotencyRecord.id))
            ok = taken.first() is not None
            await db.commit()
            return ok

    async def complete(self, key: str, result: dict[str, Any]) -> None:
        async with org_session(self.org_id) as db:
            await db.execute(update(m.IdempotencyRecord).where(m.IdempotencyRecord.org_id == self.org_id,
                                                               m.IdempotencyRecord.key == key)
                             .values(status="completed", result=result, updated_at=datetime.now(timezone.utc)))
            await db.commit()

    async def release(self, key: str) -> None:
        async with org_session(self.org_id) as db:
            await db.execute(delete(m.IdempotencyRecord).where(m.IdempotencyRecord.org_id == self.org_id,
                                                               m.IdempotencyRecord.key == key,
                                                               m.IdempotencyRecord.status == "in_progress"))
            await db.commit()


class DbStateStore:
    def __init__(self, db: AsyncSession, mapping_id: uuid.UUID) -> None:
        self.db, self.mapping_id = db, mapping_id

    async def get(self, external_id: str) -> RecordState | None:
        row = (await self.db.execute(select(m.RecordState).where(m.RecordState.mapping_id == self.mapping_id,
                                                                 m.RecordState.external_id == external_id))
               ).scalar_one_or_none()
        if row is None:
            return None
        return RecordState(target_key=row.target_key, content_hash=row.content_hash, baseline=row.baseline,
                           source_updated_at=row.source_updated_at)


@dataclass
class RetryTally:
    retries: int = 0
    rate_limited: int = 0
    events: list[dict[str, Any]] = field(default_factory=list)

    async def __call__(self, rec: AttemptRecord) -> None:
        self.retries += 1
        cat = rec.error.category.value if rec.error else "unknown"
        RETRIES.labels(cat).inc()
        if rec.error and rec.error.category == ErrorCategory.RATE_LIMITED:
            self.rate_limited += 1
        self.events.append({"attempt": rec.attempt, "category": cat, "delay_s": round(rec.delay, 2),
                            "message": rec.error.safe_message if rec.error else ""})


def _jsonable(v: Any) -> Any:
    import json

    return json.loads(json.dumps(v, default=str))


# ---------------------------------------------------------------------------- record sources
async def _stored_pages(db: AsyncSession, ids: list[str], start: int, batch_size: int
                        ) -> AsyncIterator[tuple[SourcePage, list[uuid.UUID | None]]]:
    rows = (await db.execute(select(m.RecordResult).where(m.RecordResult.id.in_([uuid.UUID(i) for i in ids])))
            ).scalars().all()
    order = {uuid.UUID(i): n for n, i in enumerate(ids)}
    rows = sorted(rows, key=lambda r: order[r.id])
    for i in range(start, len(rows), batch_size):
        chunk = rows[i:i + batch_size]
        recs = [RawRecord(external_id=r.external_id, data=r.source_data, source_ref=r.source_ref,
                          updated_at=r.source_updated_at, event_id=r.event_id) for r in chunk]
        end = i + len(chunk)
        yield SourcePage(records=recs, cursor=Cursor(kind="offset", value=end), has_more=end < len(rows)), \
            [r.id for r in chunk]


async def _webhook_pages(db: AsyncSession, src_row: m.Connector, ids: list[str], start: int, batch_size: int
                         ) -> AsyncIterator[tuple[SourcePage, list[uuid.UUID | None]]]:
    conn = WebhookSourceConnector(src_row.config, None)  # type: ignore[arg-type]  (pure parsing, no runtime)
    evs = (await db.execute(select(m.InboundEvent).where(m.InboundEvent.id.in_([uuid.UUID(i) for i in ids]))
                            .order_by(m.InboundEvent.occurred_at, m.InboundEvent.received_at))).scalars().all()
    recs: list[RawRecord] = []
    for ev in evs:
        recs.extend(conn.records_from_event(WebhookEvent.model_validate(ev.payload)))
    for i in range(start, len(recs), batch_size):
        chunk = recs[i:i + batch_size]
        end = i + len(chunk)
        yield SourcePage(records=chunk, cursor=Cursor(kind="offset", value=end), has_more=end < len(recs)), \
            [None] * len(chunk)


async def _connector_pages(src_conn: Any, entity: str, cursor: Cursor | None, batch_size: int
                           ) -> AsyncIterator[tuple[SourcePage, list[uuid.UUID | None]]]:
    async for page in src_conn.fetch(entity, cursor, batch_size):
        yield page, [None] * len(page.records)


# ---------------------------------------------------------------------------- main entry
async def run_job(task: dict[str, Any]) -> TaskResult:
    org_id: uuid.UUID = task["org_id"]
    job_id = uuid.UUID(task["payload"]["job_id"])
    s = get_settings()
    async with org_session(org_id) as db:
        # Serialize admission per tenant so concurrency limits cannot be raced.
        await db.execute(text("select pg_advisory_xact_lock(hashtext(:k))"), {"k": f"admit:{org_id}"})
        job = (await db.execute(select(m.SyncJob).where(m.SyncJob.id == job_id).with_for_update())).scalar_one_or_none()
        if job is None or job.status in TERMINAL:
            return TaskResult()
        if job.cancel_requested:
            await _finish(db, job, "cancelled", "Cancelled before start")
            return TaskResult()
        mapping = await db.get(m.Mapping, job.mapping_id)
        org = await db.get(m.Organization, org_id)
        tgt_row = await db.get(m.Connector, mapping.target_connector_id)
        org_limit = int((org.settings or {}).get("max_concurrent_jobs", s.default_max_concurrent_jobs_per_org))
        running_org = (await db.execute(text("select count(*) from sync_jobs where org_id=:o and status='running' "
                                             "and id<>:j"), {"o": org_id, "j": job.id})).scalar_one()
        running_tgt = (await db.execute(text(
            "select count(*) from sync_jobs j join mappings mp on mp.id=j.mapping_id where j.org_id=:o and "
            "j.status='running' and j.id<>:j and mp.target_connector_id=:t"),
            {"o": org_id, "j": job.id, "t": tgt_row.id})).scalar_one()
        if job.status != "running" and (running_org >= org_limit or running_tgt >= tgt_row.max_concurrent_jobs):
            await db.commit()
            return TaskResult(retry_in=5)   # stays queued; concurrency limit reached
        job.status = "running"
        job.attempts += 1
        job.started_at = job.started_at or datetime.now(timezone.utc)
        job.next_retry_at = None
        await db.commit()

    try:
        return await _execute(org_id, job_id, task)
    except Exception as exc:  # noqa: BLE001 - convert to job state, never crash the worker
        err = classify_exception(exc)
        if err.category == ErrorCategory.INTERNAL:
            log.exception("job crashed", extra={"fields": {"job_id": str(job_id)}})
        async with org_session(org_id) as db:
            job = await db.get(m.SyncJob, job_id)
            if err.is_transient and job.attempts < job.max_attempts:
                delay = RetryPolicy(base_delay=5, max_delay=300).backoff(job.attempts)
                job.status = "retry_waiting"
                job.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
                job.error_summary = f"{err.safe_message} (attempt {job.attempts}/{job.max_attempts}; retrying)"
                await db.commit()
                return TaskResult(retry_in=delay)
            await _finish(db, job, "failed", err.safe_message)
        return TaskResult()


async def _execute(org_id: uuid.UUID, job_id: uuid.UUID, task: dict[str, Any]) -> TaskResult:
    s = get_settings()
    async with org_session(org_id) as db:
        job = await db.get(m.SyncJob, job_id)
        mapping = await db.get(m.Mapping, job.mapping_id)
        mv = await db.get(m.MappingVersion, job.mapping_version_id)
        src_row = await db.get(m.Connector, mapping.source_connector_id)
        tgt_row = await db.get(m.Connector, mapping.target_connector_id)
        ed = await db.get(m.EntityDefinition, mapping.entity_definition_id) if mapping.entity_definition_id else None
        from .mappings import parse_spec

        spec = parse_spec(mv.spec)
        cfg = PipelineConfig(
            tenant_id=str(org_id), source_connector_id=str(src_row.id), source_system=src_row.connector_type,
            target_connector_id=str(tgt_row.id), target_entity=mapping.target_entity, mapping=spec,
            entity_schema=to_entity_schema(ed), conflict_policy=ConflictPolicy(mapping.conflict_policy),
            field_policies={k: ConflictPolicy(v) for k, v in (mapping.field_policies or {}).items()},
            retry=RetryPolicy.model_validate(job.retry_policy or {}),
        )
        # Resume point: last committed batch checkpoint.
        last = (await db.execute(select(m.JobBatch).where(m.JobBatch.job_id == job.id, m.JobBatch.status == "completed")
                                 .order_by(m.JobBatch.seq.desc()).limit(1))).scalar_one_or_none()
        await db.execute(delete(m.JobBatch).where(m.JobBatch.job_id == job.id, m.JobBatch.status != "completed"))
        seq = last.seq if last else 0
        resume = Cursor.model_validate(last.cursor_after) if last and last.cursor_after else None
        if resume is None and job.mode == "incremental" and job.trigger == "manual":
            sc = (await db.execute(select(m.SourceCursor).where(m.SourceCursor.mapping_id == mapping.id))).scalar_one_or_none()
            if sc is not None:
                saved = Cursor.model_validate(sc.cursor)
                resume = saved if src_row.connector_type == "legacy_sql" else Cursor(kind="timestamp",
                                                                                     high_watermark=saved.high_watermark)
        await db.commit()

        collector = OpEventCollector()
        tally = RetryTally()
        last_cursor: Cursor | None = resume
        cancelled = False
        async with open_connector(tgt_row, collector=collector) as tgt_conn:
            processor = RecordProcessor(cfg, target=tgt_conn, idempotency=DbIdempotencyStore(org_id),
                                        state=DbStateStore(db, mapping.id), engine=engine,
                                        metrics=PrometheusMetricsHook(), on_retry=tally)
            start_off = int(resume.value) if resume and resume.kind == "offset" and resume.value else 0
            if job.trigger in ("replay", "reprocess"):
                pages = _stored_pages(db, job.params.get("record_result_ids", []), start_off, job.batch_size)
                src_ctx = None
            elif job.trigger == "webhook":
                pages = _webhook_pages(db, src_row, job.params.get("inbound_event_ids", []), start_off, job.batch_size)
                src_ctx = None
            else:
                src_ctx = open_connector(src_row, collector=collector)
                src_conn = await src_ctx.__aenter__()
                pages = _connector_pages(src_conn, mapping.source_entity, resume, job.batch_size)
            try:
                async for page, origins in pages:
                    if await _cancel_requested(db, job.id):
                        cancelled = True
                        break
                    seq += 1
                    t0 = time.perf_counter()
                    batch = m.JobBatch(org_id=org_id, job_id=job.id, seq=seq, status="running",
                                       cursor_before=last_cursor.model_dump(mode="json") if last_cursor else None)
                    db.add(batch)
                    await db.commit()
                    outcomes = [await processor.process(r) for r in page.records]
                    await _persist_batch(db, job, mapping, batch, page, outcomes, origins, tally, collector,
                                         src_row, tgt_row)
                    last_cursor = page.cursor
                    PrometheusMetricsHook().observe("batch_seconds", time.perf_counter() - t0)
                    if task.get("id"):
                        await queue.heartbeat(db, task["id"], s.task_lease_seconds)
            finally:
                if src_ctx is not None:
                    await src_ctx.__aexit__(None, None, None)

        job = await db.get(m.SyncJob, job.id)
        await db.refresh(job)
        if cancelled:
            await _finish(db, job, "cancelled", "Cancelled by operator; completed batches were kept")
            return TaskResult()
        st = job.stats or {}
        problems = st.get("quarantined", 0) + st.get("dead_lettered", 0) + st.get("conflicts", 0)
        if job.mode == "incremental" and job.trigger == "manual" and last_cursor is not None:
            await db.execute(insert(m.SourceCursor).values(org_id=org_id, mapping_id=mapping.id,
                                                           cursor=last_cursor.model_dump(mode="json"), last_job_id=job.id)
                             .on_conflict_do_update(index_elements=["mapping_id"],
                                                    set_={"cursor": last_cursor.model_dump(mode="json"),
                                                          "last_job_id": job.id,
                                                          "updated_at": datetime.now(timezone.utc)}))
        await _finish(db, job, "partially_completed" if problems else "completed",
                      f"{problems} record(s) need attention" if problems else None)
    # Reconciliation runs after the job is final (best effort; can be regenerated from the UI).
    try:
        from .reconciliation import generate_report

        async with org_session(org_id) as db:
            await generate_report(db, job_id, actor_id=None)
            await db.commit()
    except Exception:  # noqa: BLE001
        log.warning("reconciliation failed", exc_info=True, extra={"fields": {"job_id": str(job_id)}})
    return TaskResult()


async def _cancel_requested(db: AsyncSession, job_id: uuid.UUID) -> bool:
    v = (await db.execute(select(m.SyncJob.cancel_requested).where(m.SyncJob.id == job_id))).scalar_one()
    await db.commit()
    return bool(v)


async def _persist_batch(db: AsyncSession, job: m.SyncJob, mapping: m.Mapping, batch: m.JobBatch, page: SourcePage,
                         outcomes: list[RecordOutcome], origins: list[uuid.UUID | None], tally: RetryTally,
                         collector: OpEventCollector, src_row: m.Connector, tgt_row: m.Connector) -> None:
    org_id = job.org_id
    stats = BatchStats()
    now = datetime.now(timezone.utc)
    origin_updates: list[tuple[uuid.UUID, RecordOutcome]] = []
    for raw, out, origin in zip(page.records, outcomes, origins):
        stats.total += 1
        setattr(stats, STAT_FIELD[out.status], getattr(stats, STAT_FIELD[out.status]) + 1)
        if out.status in SUCCESS:
            stats.succeeded += 1
        rr = m.RecordResult(
            org_id=org_id, job_id=job.id, batch_id=batch.id, external_id=out.external_id[:300],
            source_ref=out.source_ref[:500], source_data=_jsonable(raw.data), source_updated_at=raw.updated_at,
            event_id=raw.event_id, canonical=out.canonical.model_dump(mode="json") if out.canonical else None,
            mapped=_jsonable(out.mapped) if out.mapped is not None else None,
            traces=[t.model_dump(mode="json") for t in out.traces][:100],
            status=out.status, issues=[i.model_dump(mode="json") for i in out.issues][:50],
            error_category=out.error.category.value if out.error else None,
            error_message=out.error.message[:2000] if out.error else None, attempts=out.attempts,
            idempotency_key=out.idempotency_key, target_key=out.target_key, content_hash=out.content_hash,
        )
        db.add(rr)
        await db.flush()
        if out.written_payload is not None and out.status in SUCCESS:
            vals = dict(org_id=org_id, mapping_id=mapping.id, external_id=out.external_id, target_key=out.target_key,
                        content_hash=out.content_hash, baseline=_jsonable(out.written_payload),
                        source_updated_at=raw.updated_at, last_job_id=job.id, updated_at=now)
            await db.execute(insert(m.RecordState).values(**vals).on_conflict_do_update(
                index_elements=["mapping_id", "external_id"],
                set_={k: v for k, v in vals.items() if k not in ("org_id", "mapping_id", "external_id")}))
        if out.status == "quarantined":
            db.add(m.QuarantineRecord(org_id=org_id, record_result_id=rr.id, job_id=job.id, mapping_id=mapping.id,
                                      external_id=out.external_id[:300],
                                      error_category=out.error.category.value if out.error else "validation",
                                      reason="; ".join(f"{i.path or 'record'}: {i.message}" for i in out.issues)[:2000]
                                      or (out.error.message if out.error else "invalid")))
        elif out.status == "dead_lettered" and out.error is not None:
            prior = 0
            if origin is not None:
                prior = (await db.execute(select(m.DeadLetter.replay_count).where(
                    m.DeadLetter.record_result_id == origin))).scalar_one_or_none() or 0
            ok, why = replay_policy.is_eligible(out.error.category, prior)
            db.add(m.DeadLetter(org_id=org_id, record_result_id=rr.id, job_id=job.id, mapping_id=mapping.id,
                                external_id=out.external_id[:300], error_category=out.error.category.value,
                                reason=out.error.message[:2000], attempts=out.attempts, replay_eligible=ok,
                                eligibility_reason=why, replay_count=prior))
        elif out.status == "conflict" and out.conflict is not None:
            db.add(m.Conflict(org_id=org_id, record_result_id=rr.id, job_id=job.id, mapping_id=mapping.id,
                              external_id=out.external_id[:300], target_key=out.target_key or "",
                              field_conflicts=[c.model_dump(mode="json") for c in out.conflict.conflicts],
                              proposed_payload=_jsonable(out.conflict.payload),
                              target_snapshot=_jsonable(out.target_snapshot), policy=mapping.conflict_policy))
        if origin is not None:
            origin_updates.append((origin, out))

    # Close out the DLQ / quarantine entries that this replay/reprocess job was created for.
    for origin, out in origin_updates:
        await db.execute(update(m.DeadLetter).where(m.DeadLetter.record_result_id == origin,
                                                    m.DeadLetter.status == "replaying")
                         .values(status="replayed", resolved_at=now))
        await db.execute(update(m.QuarantineRecord).where(m.QuarantineRecord.record_result_id == origin,
                                                          m.QuarantineRecord.status == "reprocessing")
                         .values(status="reprocessed", resolved_at=now))
    if job.trigger == "webhook":
        await db.execute(update(m.InboundEvent).where(m.InboundEvent.job_id == job.id)
                         .values(status="processed"))

    stats.retries, stats.rate_limited = tally.retries, tally.rate_limited
    tally.retries = tally.rate_limited = 0
    for ev in collector.drain(org_id, tgt_row.id, job.id):
        db.add(ev)
    if tally.events:
        db.add(m.OperationalEvent(org_id=org_id, connector_id=tgt_row.id, job_id=job.id, kind="retry",
                                  detail={"batch": batch.seq, "retries": tally.events[:50]}))
        tally.events = []
    batch.status = "completed"
    batch.finished_at = now
    batch.cursor_after = page.cursor.model_dump(mode="json") if page.cursor else None
    batch.stats = stats.model_dump()
    j = await db.get(m.SyncJob, job.id)
    merged = BatchStats.model_validate(j.stats or {}).add(stats)
    j.stats = merged.model_dump()
    await db.commit()   # results + states + DLQ + checkpoint: one atomic commit


async def _finish(db: AsyncSession, job: m.SyncJob, status: str, summary: str | None) -> None:
    job.status = status
    job.finished_at = datetime.now(timezone.utc)
    job.error_summary = summary
    await audit(db, org_id=job.org_id, actor_id=None, actor_type="system", actor_label="worker",
                action=f"job.{status}", resource_type="sync_job", resource_id=job.id,
                details={"stats": job.stats, "summary": summary})
    await db.commit()
    JOBS.labels(status).inc()
