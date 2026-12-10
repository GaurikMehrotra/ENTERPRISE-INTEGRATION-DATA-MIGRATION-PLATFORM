"""Mapping definitions (declarative, serializable, versionable)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator

from ..canonical import content_hash
from ..validation.rules import FieldType


class TransformStep(BaseModel):
    op: str
    args: dict[str, Any] = Field(default_factory=dict)


class FieldMapping(BaseModel):
    """Maps one target field from one or more source paths.

    * ``source`` – a single dotted source path, or
    * ``sources`` – several paths; the value passed to the first transform is a list
      (use ``concat`` / ``coalesce``), or
    * neither, with ``default`` – a constant.
    """

    target: str
    source: str | None = None
    sources: list[str] | None = None
    type: FieldType = "any"
    required: bool = False
    default: Any = None
    transforms: list[TransformStep] = Field(default_factory=list)
    description: str = ""

    @model_validator(mode="after")
    def _check(self) -> "FieldMapping":
        if self.source and self.sources:
            raise ValueError("Use either 'source' or 'sources', not both")
        if not self.source and not self.sources and self.default is None:
            raise ValueError(f"Field '{self.target}' needs a source, sources or a default")
        return self


class MappingSpec(BaseModel):
    """The immutable body of one mapping version."""

    source_entity: str
    target_entity: str
    key_field: str = Field(description="Target field holding the stable business key, e.g. 'external_id'")
    id_source: str = Field(description="Source path that identifies the record in the source system")
    updated_at_source: str | None = Field(default=None, description="Source path of last-modified timestamp")
    fields: list[FieldMapping]
    drop_unmapped: bool = True

    def fingerprint(self) -> str:
        """Content hash used to detect identical versions and to stamp outputs."""
        return content_hash(self.model_dump(mode="json"))

    @model_validator(mode="after")
    def _unique_targets(self) -> "MappingSpec":
        seen: set[str] = set()
        for f in self.fields:
            if f.target in seen:
                raise ValueError(f"Target field '{f.target}' is mapped more than once")
            seen.add(f.target)
        return self
