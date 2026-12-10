"""Entity definitions, transformation catalog, mappings, versions, validation and previews."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from integration_core import FieldSpec, default_registry
from integration_core.connectors import RawRecord
from integration_core.sync import ConflictPolicy

from .. import models as m
from ..api_errors import bad_request, conflict
from ..audit import audit
from ..deps import Perm, get_scoped
from ..services import connectors as csvc
from ..services.mappings import create_version, discover_fields, engine, parse_spec, preview_records, target_fields
from .common import Pg, page_out, paginate, safe_payload, ser

router = APIRouter(tags=["mappings"])

MAP_FIELDS = ["id", "name", "description", "source_connector_id", "target_connector_id", "entity_definition_id",
              "source_entity", "target_entity", "conflict_policy", "field_policies", "current_version", "is_active",
              "created_at", "updated_at"]
ED_FIELDS = ["id", "name", "version", "description", "key_field", "fields", "created_at"]


@router.get("/transformations")
async def transformations() -> list[dict[str, Any]]:
    return [op.describe() for op in default_registry.list()]


# ------------------------------------------------------------------ entity definitions
class EntityIn(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,48}$")
    description: str = ""
    key_field: str
    fields: list[FieldSpec] = Field(min_length=1, max_length=200)


@router.get("/entities")
async def list_entities(ctx: Perm("entities.read")) -> list[dict[str, Any]]:
    rows = (await ctx.db.execute(select(m.EntityDefinition).where(m.EntityDefinition.org_id == ctx.org_id)
                                 .order_by(m.EntityDefinition.name, m.EntityDefinition.version.desc()))).scalars().all()
    return [ser(e, ED_FIELDS) for e in rows]


@router.post("/entities", status_code=201)
async def create_entity(body: EntityIn, ctx: Perm("entities.write")) -> dict[str, Any]:
    if body.key_field not in {f.name for f in body.fields}:
        raise bad_request("key_field must be one of the fields")
    from integration_core.validation import RuleValidator

    try:
        RuleValidator(body.fields)
    except Exception as exc:  # noqa: BLE001
        raise bad_request(f"Invalid rules: {str(exc)[:200]}") from None
    latest = (await ctx.db.execute(select(m.EntityDefinition).where(m.EntityDefinition.org_id == ctx.org_id,
                                                                    m.EntityDefinition.name == body.name)
                                   .order_by(m.EntityDefinition.version.desc()).limit(1))).scalar_one_or_none()
    ed = m.EntityDefinition(org_id=ctx.org_id, name=body.name, version=(latest.version + 1) if latest else 1,
                            description=body.description, key_field=body.key_field,
                            fields=[f.model_dump(mode="json") for f in body.fields])
    ctx.db.add(ed)
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="entity.version_created", resource_type="entity_definition", resource_id=ed.id,
                details={"name": ed.name, "version": ed.version})
    await ctx.db.commit()
    return ser(ed, ED_FIELDS)


# ------------------------------------------------------------------ mappings
class MappingIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = ""
    source_connector_id: uuid.UUID
    target_connector_id: uuid.UUID
    entity_definition_id: uuid.UUID | None = None
    source_entity: str = Field(max_length=60)
    target_entity: str = Field(max_length=60)
    conflict_policy: ConflictPolicy = ConflictPolicy.MANUAL
    field_policies: dict[str, ConflictPolicy] = Field(default_factory=dict)


class MappingPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = None
    conflict_policy: ConflictPolicy | None = None
    field_policies: dict[str, ConflictPolicy] | None = None
    is_active: bool | None = None


class VersionIn(BaseModel):
    spec: dict[str, Any]
    notes: str = Field(default="", max_length=1000)


class PreviewIn(BaseModel):
    spec: dict[str, Any]
    limit: int = Field(default=10, ge=1, le=50)
    records: list[dict[str, Any]] | None = Field(default=None, max_length=50,
                                                 description="Optional ad-hoc records instead of live samples")


async def _mapping_out(ctx: Any, mp: m.Mapping) -> dict[str, Any]:
    src = await ctx.db.get(m.Connector, mp.source_connector_id)
    tgt = await ctx.db.get(m.Connector, mp.target_connector_id)
    return ser(mp, MAP_FIELDS, source_connector_name=src.name if src else None,
               target_connector_name=tgt.name if tgt else None,
               source_connector_type=src.connector_type if src else None)


@router.get("/mappings")
async def list_mappings(ctx: Perm("mappings.read"), p: Pg, q: str | None = None) -> dict:
    stmt = select(m.Mapping).where(m.Mapping.org_id == ctx.org_id).order_by(m.Mapping.created_at.desc())
    if q:
        stmt = stmt.where(m.Mapping.name.ilike(f"%{q[:50]}%"))
    rows, total = await paginate(ctx.db, stmt, p)
    return page_out([await _mapping_out(ctx, x) for x in rows], total, p)


@router.post("/mappings", status_code=201)
async def create_mapping(body: MappingIn, ctx: Perm("mappings.write")) -> dict[str, Any]:
    src = await get_scoped(ctx, m.Connector, body.source_connector_id, "Source connector")
    tgt = await get_scoped(ctx, m.Connector, body.target_connector_id, "Target connector")
    if src.role != "source" or tgt.role != "target":
        raise bad_request("Choose a source connector and a target connector")
    if body.entity_definition_id:
        await get_scoped(ctx, m.EntityDefinition, body.entity_definition_id, "Entity definition")
    mp = m.Mapping(org_id=ctx.org_id, **body.model_dump(mode="json", exclude={"source_connector_id",
                                                                              "target_connector_id",
                                                                              "entity_definition_id"}),
                   source_connector_id=src.id, target_connector_id=tgt.id,
                   entity_definition_id=body.entity_definition_id)
    ctx.db.add(mp)
    try:
        await ctx.db.flush()
    except Exception:  # noqa: BLE001
        raise conflict("A mapping with this name already exists") from None
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="mapping.created", resource_type="mapping", resource_id=mp.id, details={"name": mp.name})
    await ctx.db.commit()
    return await _mapping_out(ctx, mp)


@router.get("/mappings/{mapping_id}")
async def get_mapping(mapping_id: uuid.UUID, ctx: Perm("mappings.read")) -> dict[str, Any]:
    mp = await get_scoped(ctx, m.Mapping, mapping_id, "Mapping")
    out = await _mapping_out(ctx, mp)
    mv = (await ctx.db.execute(select(m.MappingVersion).where(m.MappingVersion.mapping_id == mp.id,
                                                              m.MappingVersion.version == mp.current_version))
          ).scalar_one_or_none()
    out["current_spec"] = mv.spec if mv else None
    ed = await ctx.db.get(m.EntityDefinition, mp.entity_definition_id) if mp.entity_definition_id else None
    out["entity_definition"] = ser(ed, ED_FIELDS) if ed else None
    return out


@router.patch("/mappings/{mapping_id}")
async def update_mapping(mapping_id: uuid.UUID, body: MappingPatch, ctx: Perm("mappings.write")) -> dict[str, Any]:
    mp = await get_scoped(ctx, m.Mapping, mapping_id, "Mapping")
    changes = body.model_dump(mode="json", exclude_none=True)
    for k, v in changes.items():
        setattr(mp, k, v)
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="mapping.updated", resource_type="mapping", resource_id=mp.id, details=changes)
    await ctx.db.commit()
    return await _mapping_out(ctx, mp)


@router.get("/mappings/{mapping_id}/versions")
async def versions(mapping_id: uuid.UUID, ctx: Perm("mappings.read")) -> list[dict[str, Any]]:
    mp = await get_scoped(ctx, m.Mapping, mapping_id, "Mapping")
    rows = (await ctx.db.execute(select(m.MappingVersion, m.User.email).outerjoin(m.User, m.User.id == m.MappingVersion.created_by)
                                 .where(m.MappingVersion.mapping_id == mp.id).order_by(m.MappingVersion.version.desc()))).all()
    return [ser(v, ["id", "version", "spec", "fingerprint", "notes", "created_at"], created_by=email,
                is_current=v.version == mp.current_version) for v, email in rows]


@router.post("/mappings/{mapping_id}/versions", status_code=201)
async def save_version(mapping_id: uuid.UUID, body: VersionIn, ctx: Perm("mappings.write")) -> dict[str, Any]:
    mp = await get_scoped(ctx, m.Mapping, mapping_id, "Mapping")
    spec = parse_spec(body.spec)
    ed = await ctx.db.get(m.EntityDefinition, mp.entity_definition_id) if mp.entity_definition_id else None
    mv = await create_version(ctx.db, mp, spec, ctx.user.id, body.notes, ed)
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="mapping.version_created", resource_type="mapping", resource_id=mp.id,
                details={"version": mv.version, "fingerprint": mv.fingerprint[:12]})
    await ctx.db.commit()
    return ser(mv, ["id", "version", "fingerprint", "notes", "created_at"])


@router.post("/mappings/{mapping_id}/versions/{version}/restore", status_code=201)
async def restore_version(mapping_id: uuid.UUID, version: int, ctx: Perm("mappings.write")) -> dict[str, Any]:
    """Make an old version current by copying it into a NEW version (history is never rewritten)."""
    mp = await get_scoped(ctx, m.Mapping, mapping_id, "Mapping")
    old = (await ctx.db.execute(select(m.MappingVersion).where(m.MappingVersion.mapping_id == mp.id,
                                                               m.MappingVersion.version == version))).scalar_one_or_none()
    if old is None:
        raise bad_request("Version not found")
    ed = await ctx.db.get(m.EntityDefinition, mp.entity_definition_id) if mp.entity_definition_id else None
    mv = await create_version(ctx.db, mp, parse_spec(old.spec), ctx.user.id, f"Restored from v{version}", ed)
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="mapping.version_restored", resource_type="mapping", resource_id=mp.id,
                details={"from": version, "to": mv.version})
    await ctx.db.commit()
    return ser(mv, ["id", "version", "fingerprint", "notes", "created_at"])


@router.post("/mappings/{mapping_id}/validate")
async def validate_mapping(mapping_id: uuid.UUID, body: VersionIn, ctx: Perm("mappings.preview")) -> dict[str, Any]:
    mp = await get_scoped(ctx, m.Mapping, mapping_id, "Mapping")
    spec = parse_spec(body.spec)
    ed = await ctx.db.get(m.EntityDefinition, mp.entity_definition_id) if mp.entity_definition_id else None
    issues = engine.validate_spec(spec, target_fields=target_fields(ed))
    return {"valid": not any(i.severity == "error" for i in issues), "issues": [i.model_dump() for i in issues]}


@router.post("/mappings/{mapping_id}/preview")
async def preview(mapping_id: uuid.UUID, body: PreviewIn, ctx: Perm("mappings.preview")) -> dict[str, Any]:
    """Apply an (unsaved) mapping to actual source records and show original vs transformed values."""
    mp = await get_scoped(ctx, m.Mapping, mapping_id, "Mapping")
    spec = parse_spec(body.spec)
    ed = await ctx.db.get(m.EntityDefinition, mp.entity_definition_id) if mp.entity_definition_id else None
    if body.records is not None:
        raws = [RawRecord(external_id=str(r.get(spec.id_source, i)), data=r, source_ref=f"ad-hoc #{i}")
                for i, r in enumerate(body.records)]
    else:
        src = await ctx.db.get(m.Connector, mp.source_connector_id)
        if src.connector_type == "webhook":
            last = (await ctx.db.execute(select(m.InboundEvent).where(m.InboundEvent.connector_id == src.id)
                                         .order_by(m.InboundEvent.received_at.desc()).limit(body.limit))).scalars().all()
            from integration_core.connectors.builtin import WebhookSourceConnector
            from integration_core.webhooks import WebhookEvent

            wc = WebhookSourceConnector(src.config, None)  # type: ignore[arg-type]
            raws = [r for ev in last for r in wc.records_from_event(WebhookEvent.model_validate(ev.payload))]
        else:
            async with csvc.open_connector(src, actor_id=str(ctx.user.id)) as conn:
                raws = await conn.sample(spec.source_entity, body.limit)
    issues = engine.validate_spec(spec, source_fields=[f["path"] for f in discover_fields(raws)] if raws else None,
                                  target_fields=target_fields(ed))
    rows = preview_records(spec, ed, raws)
    for r in rows:
        r["source"] = safe_payload(r["source"])
    return {"spec_issues": [i.model_dump() for i in issues], "source_fields": discover_fields(raws),
            "target_fields": ed.fields if ed else None, "records": rows,
            "summary": {"total": len(rows), "valid": sum(r["status"] == "valid" for r in rows)}}


@router.get("/mappings/{mapping_id}/source-fields")
async def source_fields(mapping_id: uuid.UUID, ctx: Perm("mappings.read"), limit: int = Query(20, ge=1, le=50)) -> dict:
    mp = await get_scoped(ctx, m.Mapping, mapping_id, "Mapping")
    src = await ctx.db.get(m.Connector, mp.source_connector_id)
    if src.connector_type == "webhook":
        return {"fields": []}
    async with csvc.open_connector(src, actor_id=str(ctx.user.id)) as conn:
        raws = await conn.sample(mp.source_entity, limit)
    return {"fields": discover_fields(raws)}
