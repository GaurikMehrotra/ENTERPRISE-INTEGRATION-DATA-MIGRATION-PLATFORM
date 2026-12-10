"""Declarative, deterministic field rules (no code execution).

A :class:`FieldSpec` describes one canonical field: type, required flag and a list of
:class:`Rule` objects. ``RuleValidator`` evaluates them and returns field-level issues.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..paths import MISSING, get_path
from .base import ValidationIssue, ValidationResult, preview

FieldType = Literal["string", "integer", "number", "decimal", "boolean", "date", "datetime", "object", "array", "any"]

RuleKind = Literal[
    "min_length", "max_length", "min", "max", "one_of", "email", "pattern", "country_code",
    "currency_code", "not_blank", "phone",
]

_EMAIL = re.compile(r"^[A-Za-z0-9._%+'-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24}$")
_PHONE = re.compile(r"^\+?[0-9 ()\-.]{7,20}$")
MAX_PATTERN_LEN = 200
MAX_INPUT_LEN_FOR_PATTERN = 1000


class Rule(BaseModel):
    kind: RuleKind
    value: Any = None
    message: str | None = None


class FieldSpec(BaseModel):
    name: str                     # dotted path in the canonical payload
    type: FieldType = "string"
    required: bool = False
    description: str = ""
    rules: list[Rule] = Field(default_factory=list)


_JSON_TYPES = {
    "string": "string", "integer": "integer", "number": "number", "decimal": "string",
    "boolean": "boolean", "date": "string", "datetime": "string", "object": "object",
    "array": "array",
}


def field_specs_to_json_schema(fields: list[FieldSpec], title: str = "Entity") -> dict[str, Any]:
    """Export field specs as JSON Schema (flat dotted names become nested objects)."""
    root: dict[str, Any] = {"type": "object", "title": title, "properties": {}, "required": []}
    for f in fields:
        node = root
        parts = f.name.split(".")
        for p in parts[:-1]:
            node = node["properties"].setdefault(p, {"type": "object", "properties": {}, "required": []})
        prop: dict[str, Any] = {}
        if f.type in _JSON_TYPES:
            prop["type"] = _JSON_TYPES[f.type]
        if f.type == "date":
            prop["format"] = "date"
        if f.type == "datetime":
            prop["format"] = "date-time"
        for r in f.rules:
            if r.kind == "min_length":
                prop["minLength"] = r.value
            elif r.kind == "max_length":
                prop["maxLength"] = r.value
            elif r.kind == "min":
                prop["minimum"] = r.value
            elif r.kind == "max":
                prop["maximum"] = r.value
            elif r.kind == "one_of":
                prop["enum"] = r.value
            elif r.kind == "email":
                prop["format"] = "email"
            elif r.kind == "pattern":
                prop["pattern"] = r.value
        if f.description:
            prop["description"] = f.description
        node["properties"][parts[-1]] = prop
        if f.required:
            node["required"].append(parts[-1])
    return root


def _type_ok(t: FieldType, v: Any) -> bool:
    if t == "any":
        return True
    if t == "string":
        return isinstance(v, str)
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)
    if t == "decimal":
        if isinstance(v, (int, Decimal)) and not isinstance(v, bool):
            return True
        if isinstance(v, str):
            try:
                Decimal(v)
                return True
            except InvalidOperation:
                return False
        return False
    if t == "boolean":
        return isinstance(v, bool)
    if t == "date":
        if isinstance(v, date) and not isinstance(v, datetime):
            return True
        if isinstance(v, str):
            try:
                date.fromisoformat(v)
                return True
            except ValueError:
                return False
        return False
    if t == "datetime":
        if isinstance(v, datetime):
            return True
        if isinstance(v, str):
            try:
                datetime.fromisoformat(v)
                return True
            except ValueError:
                return False
        return False
    if t == "object":
        return isinstance(v, dict)
    if t == "array":
        return isinstance(v, list)
    return False


class RuleValidator:
    name = "rules"

    def __init__(self, fields: list[FieldSpec]) -> None:
        self.fields = fields
        for f in fields:
            for r in f.rules:
                if r.kind == "pattern":
                    if not isinstance(r.value, str) or len(r.value) > MAX_PATTERN_LEN:
                        raise ValueError(f"Pattern for {f.name} is invalid or too long")
                    re.compile(r.value)

    def validate(self, payload: dict[str, Any]) -> ValidationResult:
        issues: list[ValidationIssue] = []

        def add(path: str, code: str, msg: str, value: Any = None) -> None:
            issues.append(ValidationIssue(path=path, code=code, message=msg,
                                          value_preview=preview(value), validator=self.name))

        for f in self.fields:
            v = get_path(payload, f.name)
            if v is MISSING or v is None or (isinstance(v, str) and v == ""):
                if f.required:
                    add(f.name, "required", f"'{f.name}' is required but missing or empty")
                continue
            if not _type_ok(f.type, v):
                add(f.name, "invalid_type", f"'{f.name}' must be of type {f.type}", v)
                continue
            for r in f.rules:
                msg = r.message
                if r.kind == "not_blank" and isinstance(v, str) and not v.strip():
                    add(f.name, "blank", msg or f"'{f.name}' must not be blank", v)
                elif r.kind == "min_length" and len(v) < int(r.value):
                    add(f.name, "too_short", msg or f"'{f.name}' must be at least {r.value} characters", v)
                elif r.kind == "max_length" and len(v) > int(r.value):
                    add(f.name, "too_long", msg or f"'{f.name}' must be at most {r.value} characters", v)
                elif r.kind == "min" and Decimal(str(v)) < Decimal(str(r.value)):
                    add(f.name, "below_min", msg or f"'{f.name}' must be ≥ {r.value}", v)
                elif r.kind == "max" and Decimal(str(v)) > Decimal(str(r.value)):
                    add(f.name, "above_max", msg or f"'{f.name}' must be ≤ {r.value}", v)
                elif r.kind == "one_of" and v not in (r.value or []):
                    add(f.name, "not_allowed", msg or f"'{f.name}' must be one of {r.value}", v)
                elif r.kind == "email" and not (isinstance(v, str) and _EMAIL.match(v)):
                    add(f.name, "invalid_email", msg or f"'{f.name}' is not a valid email address", v)
                elif r.kind == "phone" and not (isinstance(v, str) and _PHONE.match(v)):
                    add(f.name, "invalid_phone", msg or f"'{f.name}' is not a valid phone number", v)
                elif r.kind == "country_code" and not (isinstance(v, str) and re.fullmatch(r"[A-Z]{2}", v)):
                    add(f.name, "invalid_country", msg or f"'{f.name}' must be an ISO-3166 alpha-2 code", v)
                elif r.kind == "currency_code" and not (isinstance(v, str) and re.fullmatch(r"[A-Z]{3}", v)):
                    add(f.name, "invalid_currency", msg or f"'{f.name}' must be an ISO-4217 code", v)
                elif r.kind == "pattern":
                    s = str(v)
                    if len(s) > MAX_INPUT_LEN_FOR_PATTERN or not re.fullmatch(r.value, s):
                        add(f.name, "pattern_mismatch", msg or f"'{f.name}' has an invalid format", v)
        return ValidationResult(valid=not issues, issues=issues, validators=[self.name])
