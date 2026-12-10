"""Synchronization jobs, batches and the record explorer."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from integration_core.sync import RetryPolicy

from .. import models as m
from ..api_errors import bad_request
from ..audit import audit
from ..deps import Perm, get_scoped
from ..services import jobs as jsvc
from .common import Pg, page_out, paginate, safe_payload, ser

router = APIRouter(tags=["jobs"])

JOB_FIELDS = ["id", "mapping_id", "mapping_version_id", "trigger", "mode", "status", "batch_size", "stats", "attempts",
              "max_attempts", "cancel_requested", "error_summary", "parent_job_id", "is_demo", "created_at",
              "started_at", "finished_at", "next_retry_at", "retry_policy"]
BATCH_FIELDS = ["id", "seq", "status", "cursor_before", "cursor_after", "stats", "started_at", "finished_at"]
REC_FIELDS = ["id", "job_id", "batch_id", "external_id", "source_ref", "status", "error_category", "error_message",
              "attempts", "target_key", "created_at"]


class JobIn(BaseModel):
    mapping_id: uuid.UUID
    mode: str = Field(default="full", pattern="^(full|incremental)$")
    batch_size: int | None = Field(default=None, ge=1, le=1000)
    mapping_version: int | None = Field(default=None, ge=1)
    max_attempts: int | None = Field(default=None, ge=1, le=10, description="Per-record write attempts")
    base_delay_seconds: float | None = Field(default=None, ge=0, le=30)


async def _job_out(ctx: Any, j: m.SyncJob) -> dict[str, Any]:
    mp = await ctx.db.get(m.Mapping, j.mapping_id)
    mv = await ctx.db.get(m.MappingVersion, j.mapping_version_id)
    dur = (j.finished_at - j.started_at).total_seconds() if j.finished_at and j.started_at else None
    total = (j.stats or {}).get("total", 0)
    return ser(j, JOB_FIELDS, mapping_name=mp.name if mp else None, mapping_version=mv.version if mv else None,
               duration_seconds=dur, throughput_per_second=round(total / dur, 2) if dur else None)


@router.get("/jobs")
async def list_jobs(ctx: Perm("jobs.read"), p: Pg, status: str | None = Query(None, max_length=30),
                    mapping_id: uuid.UUID | None = None, trigger: str | None = Query(None, max_length=20)) -> dict:
    stmt = select(m.SyncJob).where(m.SyncJob.org_id == ctx.org_id).order_by(m.SyncJob.created_at.desc())
    if status:
        stmt = stmt.where(m.SyncJob.status == status)
    if mapping_id:
        stmt = stmt.where(m.SyncJob.mapping_id == mapping_id)
    if trigger:
        stmt = stmt.where(m.SyncJob.trigger == trigger)
    rows, total = await paginate(ctx.db, stmt, p)
    return page_out([await _job_out(ctx, j) for j in rows], total, p)


@router.post("/jobs", status_code=201)
async def create_job(body: JobIn, ctx: Perm("jobs.create")) -> dict[str, Any]:
    mapping = await get_scoped(ctx, m.Mapping, body.mapping_id, "Mapping")
    settings = ctx.org.settings or {}
    retry = RetryPolicy(max_attempts=body.max_attempts or settings.get("default_max_attempts", 4),
                        base_delay=body.base_delay_seconds if body.base_delay_seconds is not None else 0.5)
    job = await jsvc.create_job(ctx.db, org_id=ctx.org_id, mapping=mapping, user_id=ctx.user.id, mode=body.mode,
                                batch_size=body.batch_size or settings.get("default_batch_size", 50), retry=retry,
                                mapping_version=body.mapping_version, actor_label=ctx.user.email, ip=ctx.ip)
    await ctx.db.commit()
    return await _job_out(ctx, job)


@router.get("/jobs/{job_id}")
async def get_job(job_id: uuid.UUID, ctx: Perm("jobs.read")) -> dict[str, Any]:
    j = await get_scoped(ctx, m.SyncJob, job_id, "Job")
    out = await _job_out(ctx, j)
    counts = dict((await ctx.db.execute(select(m.RecordResult.status, func.count()).where(m.RecordResult.job_id == j.id)
                                        .group_by(m.RecordResult.status))).all())
    out["record_counts"] = counts
    out["batch_count"] = (await ctx.db.execute(select(func.count()).select_from(m.JobBatch)
                                               .where(m.JobBatch.job_id == j.id))).scalar_one()
    out["open_issues"] = {
        "quarantined": (await ctx.db.execute(select(func.count()).select_from(m.QuarantineRecord).where(
            m.QuarantineRecord.job_id == j.id, m.QuarantineRecord.status == "open"))).scalar_one(),
        "dead_letters": (await ctx.db.execute(select(func.count()).select_from(m.DeadLetter).where(
            m.DeadLetter.job_id == j.id, m.DeadLetter.status == "open"))).scalar_one(),
        "conflicts": (await ctx.db.execute(select(func.count()).select_from(m.Conflict).where(
            m.Conflict.job_id == j.id, m.Conflict.status == "open"))).scalar_one(),
    }
    events = (await ctx.db.execute(select(m.OperationalEvent).where(m.OperationalEvent.job_id == j.id)
                                   .order_by(m.OperationalEvent.created_at.desc()).limit(50))).scalars().all()
    out["events"] = [ser(e, ["id", "kind", "detail", "created_at"]) for e in events]
    children = (await ctx.db.execute(select(m.SyncJob.id, m.SyncJob.trigger, m.SyncJob.status)
                                     .where(m.SyncJob.parent_job_id == j.id))).all()
    out["child_jobs"] = [{"id": str(c[0]), "trigger": c[1], "status": c[2]} for c in children]
    rep = (await ctx.db.execute(select(m.ReconciliationReport.id).where(m.ReconciliationReport.job_id == j.id)
                                .order_by(m.ReconciliationReport.created_at.desc()).limit(1))).scalar_one_or_none()
    out["latest_report_id"] = str(rep) if rep else None
    return out


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: uuid.UUID, ctx: Perm("jobs.cancel")) -> dict[str, Any]:
    j = await get_scoped(ctx, m.SyncJob, job_id, "Job")
    await jsvc.request_cancel(ctx.db, j)
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="job.cancel_requested", resource_type="sync_job", resource_id=j.id)
    await ctx.db.commit()
    return await _job_out(ctx, j)


@router.post("/jobs/{job_id}/rerun", status_code=201)
async def rerun(job_id: uuid.UUID, ctx: Perm("jobs.create")) -> dict[str, Any]:
    """Run the same mapping version again. Previously synced records are skipped (idempotent)."""
    j = await get_scoped(ctx, m.SyncJob, job_id, "Job")
    if j.trigger not in ("manual",):
        raise bad_request("Only manual jobs can be re-run; use replay for failures")
    mapping = await get_scoped(ctx, m.Mapping, j.mapping_id, "Mapping")
    mv = await ctx.db.get(m.MappingVersion, j.mapping_version_id)
    job = await jsvc.create_job(ctx.db, org_id=ctx.org_id, mapping=mapping, user_id=ctx.user.id, mode=j.mode,
                                batch_size=j.batch_size, retry=RetryPolicy.model_validate(j.retry_policy),
                                mapping_version=mv.version, parent_job_id=j.id, actor_label=ctx.user.email, ip=ctx.ip)
    await ctx.db.commit()
    return await _job_out(ctx, job)


@router.get("/jobs/{job_id}/batches")
async def batches(job_id: uuid.UUID, ctx: Perm("jobs.read"), p: Pg) -> dict:
    j = await get_scoped(ctx, m.SyncJob, job_id, "Job")
    rows, total = await paginate(ctx.db, select(m.JobBatch).where(m.JobBatch.job_id == j.id).order_by(m.JobBatch.seq), p)
    return page_out([ser(b, BATCH_FIELDS) for b in rows], total, p)


@router.get("/batches/{batch_id}")
async def batch_detail(batch_id: uuid.UUID, ctx: Perm("jobs.read")) -> dict[str, Any]:
    b = await get_scoped(ctx, m.JobBatch, batch_id, "Batch")
    recs = (await ctx.db.execute(select(m.RecordResult).where(m.RecordResult.batch_id == b.id)
                                 .order_by(m.RecordResult.created_at))).scalars().all()
    return {**ser(b, BATCH_FIELDS, job_id=str(b.job_id)), "records": [ser(r, REC_FIELDS) for r in recs]}


@router.get("/records")
async def records(ctx: Perm("records.read"), p: Pg, job_id: uuid.UUID | None = None,
                  status: str | None = Query(None, max_length=20), q: str | None = Query(None, max_length=100),
                  error_category: str | None = Query(None, max_length=30)) -> dict:
    stmt = select(m.RecordResult).where(m.RecordResult.org_id == ctx.org_id).order_by(m.RecordResult.created_at.desc())
    if job_id:
        stmt = stmt.where(m.RecordResult.job_id == job_id)
    if status:
        stmt = stmt.where(m.RecordResult.status == status)
    if error_category:
        stmt = stmt.where(m.RecordResult.error_category == error_category)
    if q:
        stmt = stmt.where(m.RecordResult.external_id.ilike(f"%{q}%") | m.RecordResult.source_ref.ilike(f"%{q}%"))
    rows, total = await paginate(ctx.db, stmt, p)
    return page_out([ser(r, REC_FIELDS) for r in rows], total, p)


@router.get("/records/{record_id}")
async def record_detail(record_id: uuid.UUID, ctx: Perm("records.read")) -> dict[str, Any]:
    r = await get_scoped(ctx, m.RecordResult, record_id, "Record")
    history = (await ctx.db.execute(select(m.RecordResult).where(m.RecordResult.org_id == ctx.org_id,
                                                                 m.RecordResult.external_id == r.external_id)
                                    .order_by(m.RecordResult.created_at.desc()).limit(20))).scalars().all()
    return ser(r, REC_FIELDS + ["source_updated_at", "event_id", "idempotency_key", "content_hash"],
               source_data=safe_payload(r.source_data), canonical=safe_payload(r.canonical),
               mapped=safe_payload(r.mapped), traces=safe_payload(r.traces), issues=r.issues,
               history=[ser(h, ["id", "job_id", "status", "created_at", "error_category"]) for h in history])
