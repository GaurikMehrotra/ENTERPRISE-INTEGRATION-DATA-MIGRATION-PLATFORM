"""Entity definitions, mapping versions and mapping previews."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from integration_core import EntitySchema, FieldSpec, MappingEngine, MappingSpec
from integration_core.paths import flatten_paths
from integration_core.sync.pipeline import PipelineConfig, RecordOutcome, RecordProcessor

from .. import models as m
from ..api_errors import bad_request

engine = MappingEngine()

CUSTOMER_FIELDS: list[dict[str, Any]] = [
    {"name": "external_id", "type": "string", "required": True, "rules": [{"kind": "max_length", "value": 64}]},
    {"name": "full_name", "type": "string", "required": True,
     "rules": [{"kind": "not_blank"}, {"kind": "max_length", "value": 200}]},
    {"name": "email", "type": "string", "required": True, "rules": [{"kind": "email"}]},
    {"name": "phone", "type": "string", "required": False, "rules": [{"kind": "phone"}]},
    {"name": "company", "type": "string", "required": False, "rules": [{"kind": "max_length", "value": 200}]},
    {"name": "country", "type": "string", "required": False, "rules": [{"kind": "country_code"}]},
    {"name": "lifetime_value", "type": "decimal", "required": False, "rules": [{"kind": "min", "value": 0}]},
    {"name": "is_active", "type": "boolean", "required": False, "rules": []},
    {"name": "signup_date", "type": "date", "required": False, "rules": []},
    {"name": "address.city", "type": "string", "required": False, "rules": []},
    {"name": "address.postal_code", "type": "string", "required": False, "rules": [{"kind": "max_length", "value": 16}]},
]


def to_entity_schema(ed: m.EntityDefinition | None) -> EntitySchema | None:
    if ed is None:
        return None
    return EntitySchema(entity_type=ed.name, version=ed.version, description=ed.description, key_field=ed.key_field,
                        fields=[FieldSpec.model_validate(f) for f in ed.fields])


def parse_spec(spec: dict[str, Any]) -> MappingSpec:
    try:
        return MappingSpec.model_validate(spec)
    except ValidationError as exc:
        details = [{"path": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in exc.errors(include_url=False)[:20]]
        raise bad_request("Mapping specification is invalid", details) from None


def target_fields(ed: m.EntityDefinition | None) -> dict[str, dict[str, Any]] | None:
    if ed is None:
        return None
    return {f["name"]: f for f in ed.fields}


async def create_version(db: AsyncSession, mapping: m.Mapping, spec: MappingSpec, user_id: uuid.UUID | None,
                         notes: str, ed: m.EntityDefinition | None) -> m.MappingVersion:
    issues = engine.validate_spec(spec, target_fields=target_fields(ed))
    errors = [i.model_dump() for i in issues if i.severity == "error"]
    if errors:
        raise bad_request("Mapping has errors and cannot be saved", errors)
    latest = (await db.execute(select(m.MappingVersion).where(m.MappingVersion.mapping_id == mapping.id)
                               .order_by(m.MappingVersion.version.desc()).limit(1))).scalar_one_or_none()
    if latest is not None and latest.fingerprint == spec.fingerprint():
        raise bad_request("This mapping is identical to the current version; nothing to save")
    next_v = (await db.execute(select(func.coalesce(func.max(m.MappingVersion.version), 0))
                               .where(m.MappingVersion.mapping_id == mapping.id))).scalar_one() + 1
    mv = m.MappingVersion(org_id=mapping.org_id, mapping_id=mapping.id, version=next_v,
                          spec=spec.model_dump(mode="json"), fingerprint=spec.fingerprint(), notes=notes,
                          created_by=user_id)
    db.add(mv)
    mapping.current_version = next_v
    mapping.source_entity = spec.source_entity
    mapping.target_entity = spec.target_entity
    return mv


class _NoState:
    async def get(self, external_id: str) -> None:
        return None


def preview_records(spec: MappingSpec, ed: m.EntityDefinition | None, raws: list[Any]) -> list[dict[str, Any]]:
    """Map + validate sample records without writing anything."""
    cfg = PipelineConfig(tenant_id="preview", source_connector_id="preview", source_system="preview",
                         target_connector_id="preview", target_entity=spec.target_entity, mapping=spec,
                         entity_schema=to_entity_schema(ed))
    proc = RecordProcessor(cfg, target=None, idempotency=None, state=_NoState(), engine=engine)  # type: ignore[arg-type]
    out = []
    for raw in raws:
        staged = proc.map_and_validate(raw)
        if isinstance(staged, RecordOutcome):
            out.append({"external_id": raw.external_id, "source_ref": raw.source_ref, "source": raw.data,
                        "status": "invalid", "output": staged.mapped, "issues": [i.model_dump() for i in staged.issues],
                        "traces": [t.model_dump(mode="json") for t in staged.traces]})
        else:
            canonical, traces = staged
            out.append({"external_id": raw.external_id, "source_ref": raw.source_ref, "source": raw.data,
                        "status": "valid", "output": canonical.payload, "issues": [],
                        "traces": [t.model_dump(mode="json") for t in traces]})
    return out


def discover_fields(raws: list[Any]) -> list[dict[str, Any]]:
    fields: dict[str, Any] = {}
    for r in raws:
        for p, v in flatten_paths(r.data).items():
            fields.setdefault(p, v)
    return [{"path": p, "sample": (str(v)[:80] if v is not None else None)} for p, v in fields.items()]
