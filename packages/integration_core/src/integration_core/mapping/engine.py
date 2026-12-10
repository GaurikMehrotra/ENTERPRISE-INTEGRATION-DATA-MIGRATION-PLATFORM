"""Mapping engine: applies a MappingSpec to a source record and returns a full trace."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ..errors import ErrorCategory
from ..paths import MISSING, get_path, parse_path, set_path
from ..validation.base import ValidationIssue, preview
from ..validation.rules import _type_ok
from .models import FieldMapping, MappingSpec
from .transforms import TransformError, TransformRegistry, default_registry


class FieldTrace(BaseModel):
    target: str
    source: str | list[str] | None
    original: Any = None
    transformed: Any = None
    steps: list[dict[str, Any]] = Field(default_factory=list)  # [{op, output}] for preview
    error: str | None = None
    used_default: bool = False


class MappingResult(BaseModel):
    output: dict[str, Any]
    traces: list[FieldTrace]
    issues: list[ValidationIssue]
    mapping_fingerprint: str

    @property
    def ok(self) -> bool:
        return not self.issues


class MappingIssue(BaseModel):
    severity: str  # error | warning
    path: str
    message: str


class MappingEngine:
    def __init__(self, registry: TransformRegistry | None = None) -> None:
        self.registry = registry or default_registry

    # ------------------------------------------------------------ static validation
    def validate_spec(self, spec: MappingSpec, *, source_fields: list[str] | None = None,
                      target_fields: dict[str, dict[str, Any]] | None = None) -> list[MappingIssue]:
        """Check a mapping before saving: transforms exist, args valid, paths parse,
        sources exist (if known), required target fields are covered (if known)."""
        issues: list[MappingIssue] = []
        known = set(source_fields or [])
        for f in spec.fields:
            try:
                parse_path(f.target)
            except ValueError as e:
                issues.append(MappingIssue(severity="error", path=f.target, message=str(e)))
            for src in ([f.source] if f.source else []) + (f.sources or []):
                try:
                    parse_path(src)
                except ValueError as e:
                    issues.append(MappingIssue(severity="error", path=f.target, message=str(e)))
                    continue
                if source_fields is not None and src not in known:
                    issues.append(MappingIssue(severity="warning", path=f.target,
                                               message=f"Source field '{src}' was not found in sampled records"))
            for step in f.transforms:
                try:
                    self.registry.validate_args(step.op, step.args)
                except TransformError as e:
                    issues.append(MappingIssue(severity="error", path=f.target, message=str(e)))
            if f.sources and (not f.transforms or f.transforms[0].op not in {"concat", "coalesce"}):
                issues.append(MappingIssue(severity="error", path=f.target,
                                           message="Multiple sources require 'concat' or 'coalesce' as the first transform"))
        if target_fields:
            mapped = {f.target for f in spec.fields}
            for name, meta in target_fields.items():
                if meta.get("required") and name not in mapped:
                    issues.append(MappingIssue(severity="error", path=name,
                                               message=f"Required target field '{name}' is not mapped"))
            for f in spec.fields:
                if f.target not in target_fields:
                    issues.append(MappingIssue(severity="warning", path=f.target,
                                               message=f"'{f.target}' is not defined in the target entity"))
        if spec.key_field not in {f.target for f in spec.fields}:
            issues.append(MappingIssue(severity="error", path=spec.key_field,
                                       message="Key field must be mapped"))
        return issues

    # ------------------------------------------------------------ execution
    def apply(self, spec: MappingSpec, record: dict[str, Any]) -> MappingResult:
        output: dict[str, Any] = {}
        traces: list[FieldTrace] = []
        issues: list[ValidationIssue] = []
        for f in spec.fields:
            trace = self._apply_field(f, record)
            traces.append(trace)
            if trace.error:
                issues.append(ValidationIssue(path=f.target, code="transform_failed", message=trace.error,
                                              category=ErrorCategory.MAPPING,
                                              value_preview=preview(trace.original), validator="mapping"))
                continue
            val = trace.transformed
            if val is None:
                if f.required:
                    issues.append(ValidationIssue(path=f.target, code="required",
                                                  message=f"'{f.target}' is required but the source value is empty",
                                                  category=ErrorCategory.MAPPING,
                                                  value_preview=preview(trace.original), validator="mapping"))
                    continue
            elif f.type != "any" and not _type_ok(f.type, val):
                issues.append(ValidationIssue(path=f.target, code="invalid_type",
                                              message=f"'{f.target}' expected {f.type} after transforms",
                                              category=ErrorCategory.MAPPING,
                                              value_preview=preview(val), validator="mapping"))
                continue
            set_path(output, f.target, val)
        return MappingResult(output=output, traces=traces, issues=issues, mapping_fingerprint=spec.fingerprint())

    def _apply_field(self, f: FieldMapping, record: dict[str, Any]) -> FieldTrace:
        if f.sources:
            raw = [None if (v := get_path(record, s)) is MISSING else v for s in f.sources]
            src: str | list[str] | None = f.sources
        elif f.source:
            v = get_path(record, f.source)
            raw = None if v is MISSING else v
            src = f.source
        else:
            raw, src = None, None
        trace = FieldTrace(target=f.target, source=src, original=raw)
        value: Any = raw
        try:
            for step in f.transforms:
                value = self.registry.apply(step.op, value, step.args)
                trace.steps.append({"op": step.op, "output": value})
        except TransformError as e:
            trace.error = str(e)
            return trace
        if (value is None or value == "") and f.default is not None:
            value = f.default
            trace.used_default = True
        trace.transformed = value
        return trace
