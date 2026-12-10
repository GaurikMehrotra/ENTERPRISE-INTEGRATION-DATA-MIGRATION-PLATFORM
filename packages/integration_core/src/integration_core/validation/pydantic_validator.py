"""Validators backed by Pydantic models and (optionally) JSON Schema."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ValidationError

from .base import ValidationIssue, ValidationResult, preview


def _loc_to_path(loc: tuple[Any, ...]) -> str:
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += ("." if out else "") + str(part)
    return out


class PydanticModelValidator:
    """Validate (and coerce) a payload with a Pydantic v2 model."""

    def __init__(self, model: type[BaseModel], name: str | None = None) -> None:
        self.model = model
        self.name = name or f"pydantic:{model.__name__}"

    def validate(self, payload: dict[str, Any]) -> ValidationResult:
        try:
            obj = self.model.model_validate(payload)
        except ValidationError as exc:
            issues = [
                ValidationIssue(
                    path=_loc_to_path(tuple(e["loc"])),
                    code=e["type"],
                    message=e["msg"],
                    value_preview=preview(e.get("input")) if not isinstance(e.get("input"), dict) else None,
                    validator=self.name,
                )
                for e in exc.errors(include_url=False)
            ]
            return ValidationResult(valid=False, issues=issues, validators=[self.name])
        return ValidationResult.ok(self.name, normalized=obj.model_dump(mode="json"))


class JsonSchemaValidator:
    """Validate against a JSON Schema document. Requires the ``jsonschema`` extra."""

    def __init__(self, schema: dict[str, Any], name: str = "jsonschema") -> None:
        try:
            import jsonschema  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover
            raise ImportError("Install integration-core[jsonschema] to use JsonSchemaValidator") from exc
        self._validator = jsonschema.Draft202012Validator(schema)
        self.name = name

    def validate(self, payload: dict[str, Any]) -> ValidationResult:
        issues = [
            ValidationIssue(path=_loc_to_path(tuple(err.absolute_path)), code=str(err.validator),
                            message=err.message[:300], validator=self.name)
            for err in self._validator.iter_errors(payload)
        ]
        return ValidationResult(valid=not issues, issues=issues, validators=[self.name])
