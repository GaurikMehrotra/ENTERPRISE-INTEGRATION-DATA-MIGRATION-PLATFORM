"""Job creation, cancellation, replay and reprocessing (control-plane side)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from integration_core.sync import ReplayPolicy, RetryPolicy

from .. import models as m
from ..api_errors import bad_request, conflict
from ..audit import audit
from .queue import enqueue

TERMINAL = {"completed", "partially_completed", "failed", "cancelled"}
replay_policy = ReplayPolicy()


async def create_job(db: AsyncSession, *, org_id: uuid.UUID, mapping: m.Mapping, user_id: uuid.UUID | None,
                     trigger: str = "manual", mode: str = "full", params: dict[str, Any] | None = None,
                     batch_size: int = 50, retry: RetryPolicy | None = None, mapping_version: int | None = None,
                     parent_job_id: uuid.UUID | None = None, actor_label: str = "", ip: str | None = None,
                     actor_type: str = "user") -> m.SyncJob:
    if not mapping.is_active:
        raise conflict("Mapping is disabled")
    if mapping.current_version < 1:
        raise bad_request("Mapping has no saved version yet")
    v = mapping_version or mapping.current_version
    mv = (await db.execute(select(m.MappingVersion).where(m.MappingVersion.mapping_id == mapping.id,
                                                          m.MappingVersion.version == v))).scalar_one_or_none()
    if mv is None:
        raise bad_request(f"Mapping version {v} does not exist")
    src = await db.get(m.Connector, mapping.source_connector_id)
    if src is None or not src.is_active:
        raise conflict("Source connector is disabled")
    if trigger == "manual" and src.connector_type == "webhook":
        raise bad_request("Webhook sources run automatically when events arrive")
    job = m.SyncJob(org_id=org_id, mapping_id=mapping.id, mapping_version_id=mv.id, trigger=trigger, mode=mode,
                    params=params or {}, batch_size=batch_size, retry_policy=(retry or RetryPolicy()).model_dump(),
                    parent_job_id=parent_job_id, created_by=user_id, status="queued",
                    is_demo=bool(src.is_demo), stats={})
    db.add(job)
    await db.flush()
    await enqueue(db, org_id, "run_job", {"job_id": str(job.id)})   # same transaction: outbox
    await audit(db, org_id=org_id, actor_id=user_id, actor_type=actor_type, actor_label=actor_label, ip=ip,
                action="job.created", resource_type="sync_job", resource_id=job.id,
                details={"mapping_id": str(mapping.id), "version": v, "trigger": trigger, "mode": mode,
                         "records": len((params or {}).get("record_result_ids", []))})
    return job


async def request_cancel(db: AsyncSession, job: m.SyncJob) -> None:
    if job.status in TERMINAL:
        raise conflict(f"Job is already {job.status}")
    job.cancel_requested = True
    if job.status in ("queued", "retry_waiting"):
        # Not running: the worker will observe the flag immediately when it claims the task.
        pass


async def replay_dead_letters(db: AsyncSession, *, org_id: uuid.UUID, ids: list[uuid.UUID], user: m.User,
                              ip: str | None) -> list[m.SyncJob]:
    """Create one replay job per mapping for eligible, open DLQ entries."""
    rows = (await db.execute(select(m.DeadLetter).where(m.DeadLetter.org_id == org_id, m.DeadLetter.id.in_(ids))
                             .with_for_update())).scalars().all()
    if len(rows) != len(set(ids)):
        raise bad_request("Some dead-letter entries were not found")
    by_mapping: dict[uuid.UUID, list[m.DeadLetter]] = {}
    for dl in rows:
        if dl.status != "open":
            raise conflict(f"Entry for '{dl.external_id}' is {dl.status}")
        from integration_core.errors import ErrorCategory

        ok, why = replay_policy.is_eligible(ErrorCategory(dl.error_category), dl.replay_count)
        if not (ok and dl.replay_eligible):
            raise conflict(f"Entry for '{dl.external_id}' is not eligible for replay: {why if not ok else dl.eligibility_reason}")
        by_mapping.setdefault(dl.mapping_id, []).append(dl)
    jobs = []
    for mapping_id, dls in by_mapping.items():
        mapping = await db.get(m.Mapping, mapping_id)
        orig = await db.get(m.SyncJob, dls[0].job_id)
        version = None
        if orig is not None:
            mv = await db.get(m.MappingVersion, orig.mapping_version_id)
            version = mv.version if mv else None
        job = await create_job(db, org_id=org_id, mapping=mapping, user_id=user.id, trigger="replay",
                               params={"record_result_ids": [str(d.record_result_id) for d in dls],
                                       "dead_letter_ids": [str(d.id) for d in dls]},
                               mapping_version=version, parent_job_id=dls[0].job_id, actor_label=user.email, ip=ip)
        for d in dls:
            d.status = "replaying"
            d.replay_count += 1
            d.replay_job_id = job.id
        await audit(db, org_id=org_id, actor_id=user.id, actor_label=user.email, ip=ip, action="dlq.replayed",
                    resource_type="sync_job", resource_id=job.id, details={"count": len(dls)})
        jobs.append(job)
    return jobs


async def reprocess_quarantine(db: AsyncSession, *, org_id: uuid.UUID, ids: list[uuid.UUID], user: m.User,
                               ip: str | None) -> list[m.SyncJob]:
    """Re-run quarantined records through the *current* mapping version (after a fix)."""
    rows = (await db.execute(select(m.QuarantineRecord).where(m.QuarantineRecord.org_id == org_id,
                                                              m.QuarantineRecord.id.in_(ids)).with_for_update()
                             )).scalars().all()
    if len(rows) != len(set(ids)):
        raise bad_request("Some quarantined records were not found")
    by_mapping: dict[uuid.UUID, list[m.QuarantineRecord]] = {}
    for q in rows:
        if q.status != "open":
            raise conflict(f"Record '{q.external_id}' is already {q.status}")
        if q.error_category == "malformed":
            raise conflict(f"Record '{q.external_id}' is malformed at the source; fix the source data and re-import")
        by_mapping.setdefault(q.mapping_id, []).append(q)
    jobs = []
    for mapping_id, qs in by_mapping.items():
        mapping = await db.get(m.Mapping, mapping_id)
        job = await create_job(db, org_id=org_id, mapping=mapping, user_id=user.id, trigger="reprocess",
                               params={"record_result_ids": [str(q.record_result_id) for q in qs],
                                       "quarantine_ids": [str(q.id) for q in qs]},
                               parent_job_id=qs[0].job_id, actor_label=user.email, ip=ip)
        for q in qs:
            q.status = "reprocessing"
        jobs.append(job)
    return jobs


async def running_count(db: AsyncSession, org_id: uuid.UUID, target_connector_id: uuid.UUID | None = None) -> int:
    q = select(func.count()).select_from(m.SyncJob).where(m.SyncJob.org_id == org_id, m.SyncJob.status == "running")
    if target_connector_id is not None:
        q = q.join(m.Mapping, m.Mapping.id == m.SyncJob.mapping_id).where(
            m.Mapping.target_connector_id == target_connector_id)
    return (await db.execute(q)).scalar_one()
