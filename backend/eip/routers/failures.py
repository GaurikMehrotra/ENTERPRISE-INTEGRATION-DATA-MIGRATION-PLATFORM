"""Quarantine, dead-letter queue (replay) and conflict resolution."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from integration_core import content_hash
from integration_core.paths import set_path

from .. import models as m
from ..api_errors import bad_request, conflict
from ..audit import audit
from ..deps import Perm, get_scoped
from ..services import jobs as jsvc
from ..services.connectors import OpEventCollector, open_connector
from .common import Pg, page_out, paginate, safe_payload, ser

router = APIRouter(tags=["failures"])

Q_FIELDS = ["id", "record_result_id", "job_id", "mapping_id", "external_id", "error_category", "reason", "status",
            "resolved_at", "created_at"]
DL_FIELDS = ["id", "record_result_id", "job_id", "mapping_id", "external_id", "error_category", "reason", "attempts",
             "replay_eligible", "eligibility_reason", "replay_count", "status", "replay_job_id", "resolved_at",
             "created_at"]
C_FIELDS = ["id", "record_result_id", "job_id", "mapping_id", "external_id", "target_key", "field_conflicts", "policy",
            "status", "resolution", "resolved_at", "created_at"]


class IdsIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class DiscardIn(IdsIn):
    reason: str = Field(min_length=3, max_length=500)


# ------------------------------------------------------------------ quarantine
@router.get("/quarantine")
async def list_quarantine(ctx: Perm("quarantine.read"), p: Pg, status: str = Query("open", max_length=20),
                          job_id: uuid.UUID | None = None, error_category: str | None = Query(None, max_length=30),
                          q: str | None = Query(None, max_length=100)) -> dict:
    stmt = select(m.QuarantineRecord).where(m.QuarantineRecord.org_id == ctx.org_id).order_by(
        m.QuarantineRecord.created_at.desc())
    if status != "all":
        stmt = stmt.where(m.QuarantineRecord.status == status)
    if job_id:
        stmt = stmt.where(m.QuarantineRecord.job_id == job_id)
    if error_category:
        stmt = stmt.where(m.QuarantineRecord.error_category == error_category)
    if q:
        stmt = stmt.where(m.QuarantineRecord.external_id.ilike(f"%{q}%") | m.QuarantineRecord.reason.ilike(f"%{q}%"))
    rows, total = await paginate(ctx.db, stmt, p)
    out = []
    for r in rows:
        rr = await ctx.db.get(m.RecordResult, r.record_result_id)
        out.append(ser(r, Q_FIELDS, source_ref=rr.source_ref, issues=rr.issues, batch_id=str(rr.batch_id)))
    return page_out(out, total, p)


@router.post("/quarantine/reprocess", status_code=201)
async def reprocess(body: IdsIn, ctx: Perm("quarantine.reprocess")) -> dict[str, Any]:
    jobs = await jsvc.reprocess_quarantine(ctx.db, org_id=ctx.org_id, ids=body.ids, user=ctx.user, ip=ctx.ip)
    await ctx.db.commit()
    return {"jobs": [str(j.id) for j in jobs]}


@router.post("/quarantine/discard")
async def discard_quarantine(body: DiscardIn, ctx: Perm("quarantine.discard")) -> dict[str, Any]:
    rows = (await ctx.db.execute(select(m.QuarantineRecord).where(m.QuarantineRecord.org_id == ctx.org_id,
                                                                  m.QuarantineRecord.id.in_(body.ids),
                                                                  m.QuarantineRecord.status == "open"))).scalars().all()
    now = datetime.now(timezone.utc)
    for r in rows:
        r.status, r.resolved_by, r.resolved_at = "discarded", ctx.user.id, now
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="quarantine.discarded", resource_type="quarantine", details={"count": len(rows),
                                                                                    "reason": body.reason})
    await ctx.db.commit()
    return {"discarded": len(rows)}


# ------------------------------------------------------------------ dead letters
@router.get("/dead-letters")
async def list_dlq(ctx: Perm("dlq.read"), p: Pg, status: str = Query("open", max_length=20),
                   job_id: uuid.UUID | None = None, eligible: bool | None = None,
                   error_category: str | None = Query(None, max_length=30)) -> dict:
    stmt = select(m.DeadLetter).where(m.DeadLetter.org_id == ctx.org_id).order_by(m.DeadLetter.created_at.desc())
    if status != "all":
        stmt = stmt.where(m.DeadLetter.status == status)
    if job_id:
        stmt = stmt.where(m.DeadLetter.job_id == job_id)
    if eligible is not None:
        stmt = stmt.where(m.DeadLetter.replay_eligible.is_(eligible))
    if error_category:
        stmt = stmt.where(m.DeadLetter.error_category == error_category)
    rows, total = await paginate(ctx.db, stmt, p)
    out = []
    for r in rows:
        rr = await ctx.db.get(m.RecordResult, r.record_result_id)
        out.append(ser(r, DL_FIELDS, source_ref=rr.source_ref, target_key=rr.target_key))
    return page_out(out, total, p)


@router.post("/dead-letters/replay", status_code=201)
async def replay(body: IdsIn, ctx: Perm("dlq.replay")) -> dict[str, Any]:
    jobs = await jsvc.replay_dead_letters(ctx.db, org_id=ctx.org_id, ids=body.ids, user=ctx.user, ip=ctx.ip)
    await ctx.db.commit()
    return {"jobs": [str(j.id) for j in jobs]}


@router.post("/dead-letters/discard")
async def discard_dlq(body: DiscardIn, ctx: Perm("dlq.discard")) -> dict[str, Any]:
    rows = (await ctx.db.execute(select(m.DeadLetter).where(m.DeadLetter.org_id == ctx.org_id,
                                                            m.DeadLetter.id.in_(body.ids),
                                                            m.DeadLetter.status == "open"))).scalars().all()
    now = datetime.now(timezone.utc)
    for r in rows:
        r.status, r.resolved_by, r.resolved_at = "discarded", ctx.user.id, now
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="dlq.discarded", resource_type="dead_letter", details={"count": len(rows), "reason": body.reason})
    await ctx.db.commit()
    return {"discarded": len(rows)}


# ------------------------------------------------------------------ conflicts
@router.get("/conflicts")
async def list_conflicts(ctx: Perm("conflicts.read"), p: Pg, status: str = Query("open", max_length=20),
                         job_id: uuid.UUID | None = None) -> dict:
    stmt = select(m.Conflict).where(m.Conflict.org_id == ctx.org_id).order_by(m.Conflict.created_at.desc())
    if status != "all":
        stmt = stmt.where(m.Conflict.status == status)
    if job_id:
        stmt = stmt.where(m.Conflict.job_id == job_id)
    rows, total = await paginate(ctx.db, stmt, p)
    return page_out([ser(c, C_FIELDS) for c in rows], total, p)


@router.get("/conflicts/{conflict_id}")
async def get_conflict(conflict_id: uuid.UUID, ctx: Perm("conflicts.read")) -> dict[str, Any]:
    c = await get_scoped(ctx, m.Conflict, conflict_id, "Conflict")
    return ser(c, C_FIELDS, proposed_payload=safe_payload(c.proposed_payload),
               target_snapshot=safe_payload(c.target_snapshot))


class ResolveIn(BaseModel):
    choices: dict[str, Literal["source", "target"]] = Field(description="field -> which value wins")
    note: str = Field(default="", max_length=500)


@router.post("/conflicts/{conflict_id}/resolve")
async def resolve(conflict_id: uuid.UUID, body: ResolveIn, ctx: Perm("conflicts.resolve")) -> dict[str, Any]:
    """Explicit operator resolution: build the payload from per-field choices and write it."""
    c = await get_scoped(ctx, m.Conflict, conflict_id, "Conflict")
    if c.status != "open":
        raise conflict(f"Conflict is already {c.status}")
    fields = {fc["field"] for fc in c.field_conflicts}
    if set(body.choices) != fields:
        raise bad_request("Choose source or target for every conflicting field", sorted(fields))
    payload = dict(c.proposed_payload)
    for fc in c.field_conflicts:
        set_path(payload, fc["field"], fc["source_value"] if body.choices[fc["field"]] == "source" else fc["target_value"])
    mapping = await ctx.db.get(m.Mapping, c.mapping_id)
    tgt_row = await ctx.db.get(m.Connector, mapping.target_connector_id)
    collector = OpEventCollector()
    async with open_connector(tgt_row, collector=collector, actor_id=str(ctx.user.id)) as tgt:
        res = await tgt.upsert(mapping.target_entity, c.target_key, payload, idempotency_key=f"conflict-{c.id}")
    rr = await ctx.db.get(m.RecordResult, c.record_result_id)
    now = datetime.now(timezone.utc)
    vals = dict(org_id=ctx.org_id, mapping_id=mapping.id, external_id=c.external_id, target_key=c.target_key,
                content_hash=rr.content_hash or content_hash(payload), baseline=payload,
                source_updated_at=rr.source_updated_at, last_job_id=c.job_id, updated_at=now)
    await ctx.db.execute(insert(m.RecordState).values(**vals).on_conflict_do_update(
        index_elements=["mapping_id", "external_id"],
        set_={k: v for k, v in vals.items() if k not in ("org_id", "mapping_id", "external_id")}))
    c.status, c.resolved_by, c.resolved_at = "resolved", ctx.user.id, now
    c.resolution = {"choices": body.choices, "note": body.note, "write": res.operation}
    for ev in collector.drain(ctx.org_id, tgt_row.id, c.job_id):
        ctx.db.add(ev)
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="conflict.resolved", resource_type="conflict", resource_id=c.id,
                details={"choices": body.choices, "external_id": c.external_id, "note": body.note})
    await ctx.db.commit()
    return ser(c, C_FIELDS)


@router.post("/conflicts/{conflict_id}/dismiss")
async def dismiss(conflict_id: uuid.UUID, ctx: Perm("conflicts.resolve")) -> dict:
    c = await get_scoped(ctx, m.Conflict, conflict_id, "Conflict")
    if c.status != "open":
        raise conflict(f"Conflict is already {c.status}")
    c.status, c.resolved_by, c.resolved_at = "dismissed", ctx.user.id, datetime.now(timezone.utc)
    c.resolution = {"dismissed": True, "note": "target kept unchanged"}
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="conflict.dismissed", resource_type="conflict", resource_id=c.id)
    await ctx.db.commit()
    return ser(c, C_FIELDS)
