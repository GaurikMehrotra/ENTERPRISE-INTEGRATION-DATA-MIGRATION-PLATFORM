"""Reconciliation reports + exports, audit history, operational overview and connector health."""

from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import Response
from sqlalchemy import func, select, text

from .. import models as m
from ..audit import audit
from ..deps import Perm, get_scoped
from ..services.reconciliation import generate_report
from .common import Pg, page_out, paginate, ser

router = APIRouter(tags=["operations"])

R_FIELDS = ["id", "job_id", "summary", "balanced", "created_at"]
A_FIELDS = ["id", "actor_id", "actor_type", "actor_label", "action", "resource_type", "resource_id", "outcome",
            "correlation_id", "ip_address", "details", "created_at"]


# ------------------------------------------------------------------ reconciliation
@router.get("/reconciliation")
async def list_reports(ctx: Perm("reconciliation.read"), p: Pg, job_id: uuid.UUID | None = None,
                       balanced: bool | None = None) -> dict:
    stmt = select(m.ReconciliationReport).where(m.ReconciliationReport.org_id == ctx.org_id).order_by(
        m.ReconciliationReport.created_at.desc())
    if job_id:
        stmt = stmt.where(m.ReconciliationReport.job_id == job_id)
    if balanced is not None:
        stmt = stmt.where(m.ReconciliationReport.balanced.is_(balanced))
    rows, total = await paginate(ctx.db, stmt, p)
    return page_out([ser(r, R_FIELDS, discrepancy_count=len(r.discrepancies)) for r in rows], total, p)


@router.post("/jobs/{job_id}/reconciliation", status_code=201)
async def create_report(job_id: uuid.UUID, ctx: Perm("reconciliation.create")) -> dict[str, Any]:
    j = await get_scoped(ctx, m.SyncJob, job_id, "Job")
    r = await generate_report(ctx.db, j.id, ctx.user.id)
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="reconciliation.generated", resource_type="sync_job", resource_id=j.id)
    await ctx.db.commit()
    return ser(r, R_FIELDS, discrepancies=r.discrepancies)


@router.get("/reconciliation/{report_id}")
async def get_report(report_id: uuid.UUID, ctx: Perm("reconciliation.read")) -> dict[str, Any]:
    r = await get_scoped(ctx, m.ReconciliationReport, report_id, "Report")
    return ser(r, R_FIELDS, discrepancies=r.discrepancies)


def _csv_cell(v: Any) -> str:
    s = "" if v is None else str(v)
    return "'" + s if s and s[0] in "=+-@\t\r" else s


@router.get("/reconciliation/{report_id}/export")
async def export_report(report_id: uuid.UUID, ctx: Perm("reconciliation.export"),
                        format: str = Query("csv", pattern="^(csv|json)$")) -> Response:  # noqa: A002
    r = await get_scoped(ctx, m.ReconciliationReport, report_id, "Report")
    # Per-record dispositions for full accounting of every source record.
    rows = (await ctx.db.execute(select(m.RecordResult.external_id, m.RecordResult.source_ref, m.RecordResult.status,
                                        m.RecordResult.error_category, m.RecordResult.error_message,
                                        m.RecordResult.target_key)
                                 .where(m.RecordResult.job_id == r.job_id).order_by(m.RecordResult.created_at))).all()
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="reconciliation.exported", resource_type="reconciliation_report", resource_id=r.id,
                details={"format": format})
    await ctx.db.commit()
    fname = f"reconciliation-{r.job_id}.{format}"
    headers = {"Content-Disposition": f'attachment; filename="{fname}"'}
    if format == "json":
        body = {"report_id": str(r.id), "job_id": str(r.job_id), "generated_at": r.created_at.isoformat(),
                "summary": r.summary, "discrepancies": r.discrepancies,
                "records": [dict(zip(["external_id", "source_ref", "status", "error_category", "error_message",
                                      "target_key"], row)) for row in rows]}
        return Response(json.dumps(body, indent=2, default=str), media_type="application/json", headers=headers)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["section", "key", "value", "detail"])
    for k, v in r.summary.items():
        if not isinstance(v, (dict, list)):
            w.writerow(["summary", k, _csv_cell(v), ""])
    for k, v in (r.summary.get("dispositions") or {}).items():
        w.writerow(["disposition", k, v, ""])
    for d in r.discrepancies:
        w.writerow(["discrepancy", _csv_cell(d.get("external_id")), d.get("kind"), _csv_cell(d.get("detail"))])
    w.writerow([])
    w.writerow(["external_id", "source_ref", "status", "error_category", "error_message", "target_key"])
    for row in rows:
        w.writerow([_csv_cell(x) for x in row])
    return Response(buf.getvalue(), media_type="text/csv", headers=headers)


# ------------------------------------------------------------------ audit
@router.get("/audit")
async def audit_log(ctx: Perm("audit.read"), p: Pg, action: str | None = Query(None, max_length=80),
                    resource_type: str | None = Query(None, max_length=60), actor: str | None = Query(None, max_length=100),
                    since: datetime | None = None) -> dict:
    stmt = select(m.AuditEvent).where(m.AuditEvent.org_id == ctx.org_id).order_by(m.AuditEvent.created_at.desc())
    if action:
        stmt = stmt.where(m.AuditEvent.action.ilike(f"{action}%"))
    if resource_type:
        stmt = stmt.where(m.AuditEvent.resource_type == resource_type)
    if actor:
        stmt = stmt.where(m.AuditEvent.actor_label.ilike(f"%{actor}%"))
    if since:
        stmt = stmt.where(m.AuditEvent.created_at >= since)
    rows, total = await paginate(ctx.db, stmt, p)
    return page_out([ser(a, A_FIELDS) for a in rows], total, p)


# ------------------------------------------------------------------ operations overview
@router.get("/ops/overview")
async def overview(ctx: Perm("ops.read"), days: int = Query(14, ge=1, le=90)) -> dict[str, Any]:
    db, org = ctx.db, ctx.org_id
    since = datetime.now(timezone.utc) - timedelta(days=days)
    job_status = dict((await db.execute(select(m.SyncJob.status, func.count()).where(
        m.SyncJob.org_id == org, m.SyncJob.created_at >= since).group_by(m.SyncJob.status))).all())
    rec_status = dict((await db.execute(select(m.RecordResult.status, func.count()).where(
        m.RecordResult.org_id == org, m.RecordResult.created_at >= since).group_by(m.RecordResult.status))).all())
    open_q = (await db.execute(select(func.count()).select_from(m.QuarantineRecord).where(
        m.QuarantineRecord.org_id == org, m.QuarantineRecord.status == "open"))).scalar_one()
    open_dl = (await db.execute(select(func.count()).select_from(m.DeadLetter).where(
        m.DeadLetter.org_id == org, m.DeadLetter.status == "open"))).scalar_one()
    eligible_dl = (await db.execute(select(func.count()).select_from(m.DeadLetter).where(
        m.DeadLetter.org_id == org, m.DeadLetter.status == "open", m.DeadLetter.replay_eligible.is_(True)))).scalar_one()
    open_c = (await db.execute(select(func.count()).select_from(m.Conflict).where(
        m.Conflict.org_id == org, m.Conflict.status == "open"))).scalar_one()
    rate_limits = (await db.execute(select(func.count()).select_from(m.OperationalEvent).where(
        m.OperationalEvent.org_id == org, m.OperationalEvent.kind == "rate_limited",
        m.OperationalEvent.created_at >= since))).scalar_one()
    retries = (await db.execute(text(
        "select coalesce(sum((stats->>'retries')::int),0) from sync_jobs where org_id=:o and created_at>=:s"),
        {"o": org, "s": since})).scalar_one()
    unbalanced = (await db.execute(select(func.count()).select_from(m.ReconciliationReport).where(
        m.ReconciliationReport.org_id == org, m.ReconciliationReport.balanced.is_(False),
        m.ReconciliationReport.created_at >= since))).scalar_one()
    daily = (await db.execute(text("""
        select date_trunc('day', created_at) d,
               count(*) filter (where status in ('created','updated','unchanged','duplicate','stale')) ok,
               count(*) filter (where status = 'quarantined') quarantined,
               count(*) filter (where status = 'dead_lettered') dead_lettered,
               count(*) filter (where status = 'conflict') conflicts
        from record_results where org_id=:o and created_at>=:s group by 1 order by 1"""), {"o": org, "s": since})).all()
    durations = (await db.execute(text("""
        select j.id, mp.name, extract(epoch from (j.finished_at - j.started_at)) secs,
               coalesce((j.stats->>'total')::int, 0) total, j.status, j.finished_at
        from sync_jobs j join mappings mp on mp.id=j.mapping_id
        where j.org_id=:o and j.finished_at is not null and j.started_at is not null
        order by j.finished_at desc limit 20"""), {"o": org})).all()
    conns = (await db.execute(select(m.Connector).where(m.Connector.org_id == org).order_by(m.Connector.name))).scalars().all()
    recent = (await db.execute(select(m.SyncJob).where(m.SyncJob.org_id == org).order_by(m.SyncJob.created_at.desc())
                               .limit(8))).scalars().all()
    return {
        "window_days": days,
        "jobs_by_status": job_status, "records_by_status": rec_status,
        "open_quarantine": open_q, "open_dead_letters": open_dl, "replay_eligible": eligible_dl,
        "open_conflicts": open_c, "rate_limit_events": rate_limits, "retries": int(retries),
        "unbalanced_reports": unbalanced,
        "daily": [{"day": d.isoformat()[:10], "ok": ok, "quarantined": q, "dead_lettered": dl, "conflicts": c}
                  for d, ok, q, dl, c in daily],
        "job_durations": [{"job_id": str(i), "mapping": n, "seconds": float(s or 0), "records": t,
                           "throughput": round(t / float(s), 2) if s else None, "status": st,
                           "finished_at": f.isoformat()} for i, n, s, t, st, f in durations],
        "connectors": [{"id": str(c.id), "name": c.name, "type": c.connector_type, "role": c.role,
                        "health_status": c.health_status, "is_active": c.is_active, "is_demo": c.is_demo,
                        "last_health_at": c.last_health_at.isoformat() if c.last_health_at else None}
                       for c in conns],
        "recent_jobs": [ser(j, ["id", "status", "trigger", "stats", "created_at", "finished_at", "is_demo"]) for j in recent],
    }


@router.get("/ops/connector-health")
async def connector_health(ctx: Perm("ops.read")) -> list[dict[str, Any]]:
    db, org = ctx.db, ctx.org_id
    conns = (await db.execute(select(m.Connector).where(m.Connector.org_id == org).order_by(m.Connector.name))).scalars().all()
    out = []
    for c in conns:
        stats = (await db.execute(text("""
            select max(j.finished_at) filter (where j.status='completed'),
                   max(j.finished_at) filter (where j.status in ('failed','partially_completed')),
                   count(*) filter (where j.status='running')
            from sync_jobs j join mappings mp on mp.id=j.mapping_id
            where j.org_id=:o and (mp.source_connector_id=:c or mp.target_connector_id=:c)"""),
            {"o": org, "c": c.id})).one()
        rl = (await db.execute(select(func.count()).select_from(m.OperationalEvent).where(
            m.OperationalEvent.connector_id == c.id, m.OperationalEvent.kind == "rate_limited",
            m.OperationalEvent.created_at >= datetime.now(timezone.utc) - timedelta(days=1)))).scalar_one()
        out.append({"id": str(c.id), "name": c.name, "type": c.connector_type, "role": c.role, "is_demo": c.is_demo,
                    "is_active": c.is_active, "health_status": c.health_status, "health_message": c.health_message,
                    "latency_ms": c.health_latency_ms,
                    "last_health_at": c.last_health_at.isoformat() if c.last_health_at else None,
                    "last_successful_sync": stats[0].isoformat() if stats[0] else None,
                    "last_failed_sync": stats[1].isoformat() if stats[1] else None, "running_jobs": stats[2],
                    "rate_limit_events_24h": rl})
    return out


@router.get("/ops/events")
async def op_events(ctx: Perm("ops.read"), p: Pg, kind: str | None = Query(None, max_length=40),
                    connector_id: uuid.UUID | None = None) -> dict:
    stmt = select(m.OperationalEvent).where(m.OperationalEvent.org_id == ctx.org_id).order_by(
        m.OperationalEvent.created_at.desc())
    if kind:
        stmt = stmt.where(m.OperationalEvent.kind == kind)
    if connector_id:
        stmt = stmt.where(m.OperationalEvent.connector_id == connector_id)
    rows, total = await paginate(ctx.db, stmt, p)
    return page_out([ser(e, ["id", "connector_id", "job_id", "kind", "detail", "created_at"]) for e in rows], total, p)
