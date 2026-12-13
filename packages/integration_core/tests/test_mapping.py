import pytest

from integration_core import FieldMapping, MappingEngine, MappingSpec, TransformStep
from integration_core.mapping import TransformError, default_registry

engine = MappingEngine()


def spec(*fields, **kw):
    return MappingSpec(source_entity="s", target_entity="t", key_field="id", id_source="id", fields=list(fields), **kw)


def test_basic_mapping_with_transform_chain_and_nested_target():
    s = spec(FieldMapping(target="id", source="ID", required=True),
             FieldMapping(target="name", source="n", transforms=[TransformStep(op="collapse_whitespace"),
                                                                  TransformStep(op="title_case")]),
             FieldMapping(target="address.city", source="addr.city", transforms=[TransformStep(op="uppercase")]))
    r = engine.apply(s, {"ID": "7", "n": "  ann   lee ", "addr": {"city": "paris"}})
    assert r.output == {"id": "7", "name": "Ann Lee", "address": {"city": "PARIS"}}
    assert not r.issues
    trace = next(t for t in r.traces if t.target == "name")
    assert trace.original == "  ann   lee " and trace.transformed == "Ann Lee" and len(trace.steps) == 2


@pytest.mark.parametrize("op,args,value,expected", [
    ("trim", {}, "  a ", "a"),
    ("lowercase", {}, "AbC", "abc"),
    ("digits_only", {}, "+1 (555) 01-00", "+15550100"),
    ("truncate", {"length": 3}, "abcdef", "abc"),
    ("replace", {"old": "-", "new": ""}, "a-b-c", "abc"),
    ("split", {"separator": "@", "index": 1}, "u@example.com", "example.com"),
    ("map_values", {"mapping": {"y": True, "n": False}}, "Y", True),
    ("to_integer", {}, "42", 42),
    ("to_boolean", {}, "yes", True),
    ("to_boolean", {}, "0", False),
    ("to_date", {}, "2021-04-03", "2021-04-03"),
    ("to_decimal", {"places": 2}, "1,234.5", "1234.50"),
    ("null_if_empty", {}, "   ", None),
    ("format", {"template": "C-{value}"}, "9", "C-9"),
])
def test_registered_transforms(op, args, value, expected):
    assert default_registry.apply(op, value, args) == expected


def test_multi_source_concat_and_coalesce():
    s = spec(FieldMapping(target="id", source="id"),
             FieldMapping(target="full", sources=["first", "last"], transforms=[TransformStep(op="concat")]),
             FieldMapping(target="email", sources=["work", "home"], transforms=[TransformStep(op="coalesce")]))
    r = engine.apply(s, {"id": "1", "first": "Ann", "last": "Lee", "work": "", "home": "h@x.io"})
    assert r.output["full"] == "Ann Lee" and r.output["email"] == "h@x.io"


def test_default_and_required_handling():
    s = spec(FieldMapping(target="id", source="id", required=True),
             FieldMapping(target="country", source="c", default="US"),
             FieldMapping(target="name", source="n", required=True))
    r = engine.apply(s, {"id": "1"})
    assert r.output["country"] == "US"
    assert any(i.path == "name" for i in r.issues)


def test_bad_value_produces_field_issue_not_exception():
    s = spec(FieldMapping(target="id", source="id"),
             FieldMapping(target="signup", source="d", transforms=[TransformStep(op="to_date")]))
    r = engine.apply(s, {"id": "1", "d": "31-31-2023"})
    assert any(i.path == "signup" for i in r.issues)


def test_validate_spec_rejects_unknown_ops_bad_args_and_unknown_sources():
    s = spec(FieldMapping(target="id", source="id", transforms=[TransformStep(op="eval")]),
             FieldMapping(target="x", source="nope", transforms=[TransformStep(op="truncate", args={"length": "abc"})]))
    issues = engine.validate_spec(s, source_fields=["id"])
    msgs = " ".join(i.message for i in issues if i.severity == "error")
    assert "eval" in msgs
    assert any(i.path == "x" and i.severity == "error" for i in issues)
    assert any(i.path == "x" and i.severity == "warning" for i in issues) or "nope" in msgs


def test_spec_model_guards():
    with pytest.raises(ValueError):
        FieldMapping(target="x")  # no source, sources or default
    with pytest.raises(ValueError):
        spec(FieldMapping(target="a", source="a"), FieldMapping(target="a", source="b"))


def test_fingerprint_is_stable_and_content_sensitive():
    a = spec(FieldMapping(target="id", source="id"))
    b = spec(FieldMapping(target="id", source="id"))
    c = spec(FieldMapping(target="id", source="ID"))
    assert a.fingerprint() == b.fingerprint() != c.fingerprint()


def test_paths_never_traverse_attributes_and_reject_bad_syntax():
    from integration_core.paths import MISSING, get_path, parse_path

    class Obj:
        secret = "x"

    # Only dict keys / list indexes are followed: attribute access is impossible.
    assert get_path({"a": Obj()}, "a.secret") is MISSING
    assert get_path({"__class__": 1}, "__class__") == 1  # just a key
    for bad in ["", "a..b", "a[x]", "a[0", ".a", "x" * 300]:
        with pytest.raises(ValueError):
            parse_path(bad)


def test_unknown_transform_raises():
    with pytest.raises((TransformError, KeyError, Exception)):
        default_registry.apply("os.system", "x", {})
