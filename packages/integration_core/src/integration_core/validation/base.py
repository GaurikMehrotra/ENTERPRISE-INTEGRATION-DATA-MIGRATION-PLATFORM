"""Validation result types and the Validator protocol."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from ..errors import ErrorCategory


class ValidationIssue(BaseModel):
    path: str                       # field path, "" for record-level issues
    code: str                       # machine code, e.g. "required", "invalid_email"
    message: str                    # human readable, safe to show operators
    category: ErrorCategory = ErrorCategory.VALIDATION
    value_preview: str | None = None  # truncated/redacted preview of the offending value
    validator: str | None = None     # provenance: which validator raised it


class ValidationResult(BaseModel):
    valid: bool
    issues: list[ValidationIssue] = Field(default_factory=list)
    validators: list[str] = Field(default_factory=list)  # provenance of checks applied
    normalized: dict[str, Any] | None = None            # coerced payload if validator coerces

    @classmethod
    def ok(cls, validator: str, normalized: dict[str, Any] | None = None) -> "ValidationResult":
        return cls(valid=True, validators=[validator], normalized=normalized)

    def merge(self, other: "ValidationResult") -> "ValidationResult":
        return ValidationResult(
            valid=self.valid and other.valid,
            issues=[*self.issues, *other.issues],
            validators=[*self.validators, *other.validators],
            normalized=other.normalized if other.normalized is not None else self.normalized,
        )


@runtime_checkable
class Validator(Protocol):
    name: str

    def validate(self, payload: dict[str, Any]) -> ValidationResult: ...


def preview(value: Any, limit: int = 60) -> str | None:
    if value is None:
        return None
    s = str(value)
    return s if len(s) <= limit else s[: limit - 1] + "…"


class CompositeValidator:
    """Runs validators in order and merges results (all validators run; no short-circuit)."""

    name = "composite"

    def __init__(self, validators: list[Validator]) -> None:
        self.validators = validators

    def validate(self, payload: dict[str, Any]) -> ValidationResult:
        result = ValidationResult(valid=True)
        current = payload
        for v in self.validators:
            r = v.validate(current)
            if r.normalized is not None:
                current = r.normalized
            result = result.merge(r)
        if result.normalized is None:
            result.normalized = current
        return result
