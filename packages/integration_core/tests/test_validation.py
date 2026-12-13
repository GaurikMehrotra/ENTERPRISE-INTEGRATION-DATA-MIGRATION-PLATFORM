import pytest
from pydantic import BaseModel, Field

from integration_core import FieldSpec, Rule, RuleValidator
from integration_core.validation import (CompositeValidator, JsonSchemaValidator, PydanticModelValidator,
                                         field_specs_to_json_schema)

FIELDS = [
    FieldSpec(name="id", required=True, rules=[Rule(kind="not_blank")]),
    FieldSpec(name="email", rules=[Rule(kind="email")]),
    FieldSpec(name="country", rules=[Rule(kind="country_code")]),
    FieldSpec(name="currency", rules=[Rule(kind="currency_code")]),
    FieldSpec(name="phone", rules=[Rule(kind="phone")]),
    FieldSpec(name="tier", rules=[Rule(kind="one_of", value=["gold", "silver"])]),
    FieldSpec(name="score", type="number", rules=[Rule(kind="min", value=0), Rule(kind="max", value=100)]),
    FieldSpec(name="code", rules=[Rule(kind="pattern", value=r"^[A-Z]{3}$"), Rule(kind="max_length", value=3)]),
]
V = RuleValidator(FIELDS)

VALID = {"id": "1", "email": "a@b.io", "country": "DE", "currency": "EUR", "phone": "+49 30 123456",
         "tier": "gold", "score": 50, "code": "ABC"}


def test_valid_payload_passes():
    r = V.validate(VALID)
    assert r.valid and not r.issues


@pytest.mark.parametrize("field,value", [
    ("email", "not-an-email"), ("country", "Atlantis"), ("currency", "XYZ1"), ("phone", "abc"),
    ("tier", "bronze"), ("score", -1), ("score", 101), ("code", "abcd"), ("id", "   "),
])
def test_each_rule_rejects_bad_values_with_field_level_issue(field, value):
    r = V.validate({**VALID, field: value})
    assert not r.valid
    assert any(i.path == field for i in r.issues)
    issue = next(i for i in r.issues if i.path == field)
    assert issue.code and issue.message and issue.validator == "rules"


def test_required_missing():
    r = V.validate({k: v for k, v in VALID.items() if k != "id"})
    assert any(i.path == "id" for i in r.issues)


def test_redos_guard_rejects_overlong_patterns():
    with pytest.raises(ValueError):
        RuleValidator([FieldSpec(name="x", rules=[Rule(kind="pattern", value="a" * 1000)])])


def test_value_preview_is_truncated():
    r = V.validate({**VALID, "email": "x" * 500})
    issue = next(i for i in r.issues if i.path == "email")
    assert issue.value_preview is None or len(issue.value_preview) <= 120


class Model(BaseModel):
    id: str
    score: int = Field(ge=0)


def test_pydantic_and_composite_validators_merge_with_provenance():
    comp = CompositeValidator([V, PydanticModelValidator(Model)])
    r = comp.validate({**VALID, "score": -5})
    validators = {i.validator for i in r.issues}
    assert "rules" in validators and any(v and v.startswith("pydantic") for v in validators)


def test_json_schema_export_and_validator():
    schema = field_specs_to_json_schema(FIELDS)
    assert "id" in schema["required"]
    r = JsonSchemaValidator(schema).validate({"email": "a@b.io"})
    assert not r.valid and any(i.path == "id" or "id" in i.message for i in r.issues)
