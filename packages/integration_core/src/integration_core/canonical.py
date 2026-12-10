"""Generic canonical record envelope.

The envelope is domain-neutral: domain fields live in ``payload`` and are described by
an :class:`EntitySchema` registered in an :class:`EntitySchemaRegistry`. Project-specific
entity types (customers, suppliers, purchase orders, ...) are registered by the consuming
application, never hard-coded here.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .validation.base import ValidationResult


class ExternalId(BaseModel):
    """Identity of a record inside one external system."""

    model_config = ConfigDict(frozen=True)

    system: str       # connector type or logical system name, e.g. "legacy_crm"
    id: str           # the system's own identifier
    namespace: str | None = None  # e.g. table / endpoint / entity in that system

    def key(self) -> str:
        return f"{self.system}:{self.namespace or '-'}:{self.id}"


class Provenance(BaseModel):
    """Where a record came from. Kept with the record for audit and replay."""

    connector_type: str
    connector_id: str | None = None
    source_ref: str | None = None          # e.g. "file.csv#row=17", "GET /customers?page=3"
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    cursor: dict[str, Any] | None = None
    event_id: str | None = None            # inbound webhook / event identity, if any


def stable_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def content_hash(value: Any) -> str:
    return hashlib.sha256(stable_json(value).encode()).hexdigest()


class CanonicalRecord(BaseModel):
    """The unit of data moving through every pipeline stage."""

    tenant_id: str
    entity_type: str
    schema_version: int = 1
    external_id: ExternalId
    provenance: Provenance
    payload: dict[str, Any]
    source_updated_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def content_hash(self) -> str:
        return content_hash(self.payload)


class EntitySchema(BaseModel):
    """Declarative description of a canonical entity version.

    ``fields`` uses the same field-spec format as the validation rule engine so the same
    definition can drive mapping editors (destination fields) and validation.
    """

    entity_type: str
    version: int = 1
    description: str = ""
    key_field: str = "id"
    fields: list["FieldSpec"] = Field(default_factory=list)
    pydantic_model: type[BaseModel] | None = Field(default=None, exclude=True)

    model_config = ConfigDict(arbitrary_types_allowed=True)

    def json_schema(self) -> dict[str, Any]:
        if self.pydantic_model is not None:
            return self.pydantic_model.model_json_schema()
        from .validation.rules import field_specs_to_json_schema

        return field_specs_to_json_schema(self.fields, title=f"{self.entity_type}.v{self.version}")

    def validate_payload(self, payload: dict[str, Any]) -> ValidationResult:
        from .validation.pydantic_validator import PydanticModelValidator
        from .validation.rules import RuleValidator

        if self.pydantic_model is not None:
            return PydanticModelValidator(self.pydantic_model).validate(payload)
        return RuleValidator(self.fields).validate(payload)


class EntitySchemaRegistry:
    """Registry of entity schemas keyed by (entity_type, version)."""

    def __init__(self) -> None:
        self._schemas: dict[tuple[str, int], EntitySchema] = {}

    def register(self, schema: EntitySchema) -> EntitySchema:
        key = (schema.entity_type, schema.version)
        if key in self._schemas:
            raise ValueError(f"Entity schema {key} already registered")
        self._schemas[key] = schema
        return schema

    def get(self, entity_type: str, version: int | None = None) -> EntitySchema:
        if version is None:
            versions = [v for (t, v) in self._schemas if t == entity_type]
            if not versions:
                raise KeyError(entity_type)
            version = max(versions)
        return self._schemas[(entity_type, version)]

    def list(self) -> list[EntitySchema]:
        return sorted(self._schemas.values(), key=lambda s: (s.entity_type, s.version))


from .validation.rules import FieldSpec  # noqa: E402  (resolve forward ref)

EntitySchema.model_rebuild()

__all__ = [
    "ExternalId",
    "Provenance",
    "stable_json",
    "content_hash",
    "CanonicalRecord",
    "EntitySchema",
    "EntitySchemaRegistry",
]
