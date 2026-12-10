"""Reconciliation: account for every source record of a job and verify the target."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from integration_core import content_hash
from integration_core.connectors import Capability
from integration_core.paths import MISSING, get_path, set_path
from integration_core.sync import ReconciliationLedger

from .. import models as m
from .connectors import open_connector

VERIFY_LIMIT = 5000


def _project(data: dict, fields: list[str]) -> dict:
    out: dict = {}
    for f in fields:
        v = get_path(data, f)
        set_path(out, f, None if v is MISSING else v)
    return out


async def generate_report(db: AsyncSession, job_id: uuid.UUID, actor_id: uuid.UUID | None) -> m.ReconciliationReport:
    job = await db.get(m.SyncJob, job_id)
    mapping = await db.get(m.Mapping, job.mapping_id)
    mv = await db.get(m.MappingVersion, job.mapping_version_id)
    fields = [f["target"] for f in mv.spec["fields"]]
    counts = dict((await db.execute(select(m.RecordResult.status, func.count()).where(m.RecordResult.job_id == job.id)
                                    .group_by(m.RecordResult.status))).all())
    source_total = int((job.stats or {}).get("total", sum(counts.values())))
    ledger = ReconciliationLedger(scope=str(job.id), source_total=source_total)
    for status, n in counts.items():
        ledger.report.dispositions[status] = int(n)

    # Verify records reported as successfully synced against the live target.
    ok_rows = (await db.execute(
        select(m.RecordResult.external_id, m.RecordResult.target_key)
        .where(m.RecordResult.job_id == job.id, m.RecordResult.status.in_(["created", "updated", "unchanged", "duplicate"]))
        .limit(VERIFY_LIMIT))).all()
    states = {s.external_id: s for s in (await db.execute(
        select(m.RecordState).where(m.RecordState.mapping_id == mapping.id,
                                    m.RecordState.external_id.in_([r[0] for r in ok_rows])))).scalars()}
    tgt_row = await db.get(m.Connector, mapping.target_connector_id)
    verify_error = None
    if ok_rows:
        try:
            async with open_connector(tgt_row) as tgt:
                listing: dict[str, dict] | None = None
                if Capability.LIST in tgt.capabilities():
                    listing = {r.key: r.data for r in await tgt.list_records(mapping.target_entity, limit=VERIFY_LIMIT * 2)}
                for ext, key in ok_rows:
                    st = states.get(ext)
                    if listing is not None:
                        actual = listing.get(key or "")
                    else:
                        rec = await tgt.get(mapping.target_entity, key or "")
                        actual = rec.data if rec else None
                    expected = content_hash(_project(st.baseline, fields)) if st else None
                    ledger.verify_target(ext, expected, actual,
                                         content_hash(_project(actual, fields)) if actual is not None else None)
        except Exception as exc:  # noqa: BLE001
            from integration_core import classify_exception

            verify_error = classify_exception(exc).safe_message
    report = ledger.finish()
    summary = report.summary()
    summary.update({"job_status": job.status, "mapping": mapping.name, "mapping_version": mv.version,
                    "target_verification_error": verify_error,
                    "open_dead_letters": counts.get("dead_lettered", 0), "is_demo": job.is_demo})
    row = m.ReconciliationReport(org_id=job.org_id, job_id=job.id, summary=summary,
                                 discrepancies=[d.model_dump() for d in report.discrepancies],
                                 balanced=report.balanced and verify_error is None, created_by=actor_id)
    db.add(row)
    return row
