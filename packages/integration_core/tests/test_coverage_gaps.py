"""Behaviour of modules the other suites touched lightly: pagination strategies, path helpers, webhook source,
tenant context, structured logging and metrics, redaction filter, type checks and JSON Schema export,
canonical schema registry, REST connector discovery/health/listing, CSV edge cases."""
import io
import json
import logging
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx
import pytest
from conftest import run
from integration_core.canonical import CanonicalRecord, EntitySchema, EntitySchemaRegistry, ExternalId, Provenance
from integration_core.connectors.base import ConnectorRuntime, HealthStatus
from integration_core.connectors.builtin.csv_source import CsvSourceConnector, sniff_csv
from integration_core.connectors.builtin.rest import RestSourceConnector, RestTargetConnector
from integration_core.connectors.builtin.webhook_source import WebhookSourceConnector
from integration_core.connectors.pagination import (
    NoPagination,
    OffsetPagination,
    PageNumberPagination,
    TokenPagination,
)
from integration_core.context import TenantContext, get_correlation_id, get_tenant_context, tenant_scope
from integration_core.errors import ConfigurationError
from integration_core.observability import (
    InMemoryMetrics,
    JsonFormatter,
    NoopMetrics,
    configure_json_logging,
    log_event,
)
from integration_core.paths import MISSING, flatten_paths, get_path, set_path
from integration_core.security.redaction import REDACTED, RedactingFilter, redact
from integration_core.storage import LocalObjectStore
from integration_core.sync.primitives import Cursor
from integration_core.validation.rules import FieldSpec, Rule, RuleValidator, field_specs_to_json_schema
from integration_core.webhooks import WebhookEvent

# --- pagination --------------------------------------------------------------------------------

def test_no_pagination_reads_once():
    p = NoPagination()
    assert p.first(None, 10) == {} and p.next(None, {}, 10, 10) == (None, None)


def test_page_number_pagination_respects_total_pages_and_resume():
    p = PageNumberPagination(total_pages_path="meta.pages")
    assert p.first(Cursor(kind="page", value=3), 50) == {"page": 3, "page_size": 50}
    cur, nxt = p.next(Cursor(kind="page", value=2), {"meta": {"pages": 2}}, 50, 50)
    assert nxt is None and cur.value == 3          # last page reached by total, even though the page was full
    cur, nxt = p.next(None, {}, 50, 50)
    assert nxt == {"page": 2, "page_size": 50}


def test_offset_pagination():
    p = OffsetPagination()
    assert p.first(Cursor(kind="offset", value=40), 20) == {"offset": 40, "limit": 20}
    cur, nxt = p.next(Cursor(kind="offset", value=40), {}, 20, 20)
    assert cur.value == 60 and nxt == {"offset": 60, "limit": 20}
    assert p.next(None, {}, 5, 20)[1] is None


def test_token_pagination():
    p = TokenPagination()
    assert p.first(None, 10) == {"limit": 10}
    assert p.first(Cursor(kind="token", value="abc"), 10) == {"limit": 10, "cursor": "abc"}
    cur, nxt = p.next(None, {"next_cursor": "t2"}, 10, 10)
    assert cur.value == "t2" and nxt == {"cursor": "t2", "limit": 10}
    assert p.next(cur, {"next_cursor": None}, 10, 10) == (cur, None)


# --- paths -------------------------------------------------------------------------------------

def test_set_path_builds_nested_dicts_and_lists():
    d: dict = {}
    set_path(d, "a.b[2].c", 1)
    set_path(d, "a.x", "y")
    set_path(d, "list[1][0]", "deep")
    assert d == {"a": {"b": [None, None, {"c": 1}], "x": "y"}, "list": [None, ["deep"]]}
    with pytest.raises(ValueError, match="non-list"):
        set_path({"a": {}}, "a[0]", 1)


def test_get_path_indexes_and_defaults():
    data = {"a": [1, 2, 3], "n": None}
    assert get_path(data, "a[2]") == 3
    with pytest.raises(ValueError):
        get_path(data, "a[-1]")          # the path grammar only allows non-negative indexes
    assert get_path(data, "a[5]") is MISSING and get_path(data, "a[5]", "d") == "d"
    assert get_path(data, "n.x") is MISSING and get_path("text", "a") is MISSING


def test_flatten_paths_limits_lists_and_depth():
    flat = flatten_paths({"a": {"b": 1}, "l": [{"x": 1}, {"x": 2}, {"x": 3}, {"x": 4}], "e": {}, "s": "v"})
    assert flat == {"a.b": 1, "l[0].x": 1, "l[1].x": 2, "l[2].x": 3, "e": {}, "s": "v"}
    assert flatten_paths({"a": {"b": {"c": 1}}}, max_depth=0) == {}


# --- webhook source ----------------------------------------------------------------------------

def test_webhook_source_turns_events_into_records():
    src = WebhookSourceConnector({"entity": "customers"}, ConnectorRuntime(tenant=TenantContext(tenant_id="t")))
    ev = WebhookEvent(event_id="e1", entity="customers", occurred_at=datetime(2024, 1, 1, tzinfo=UTC),
                      data=[{"id": 1, "updated_at": "2024-02-01T00:00:00"}, {"name": "no id"}])
    recs = src.records_from_event(ev)
    assert [r.external_id for r in recs] == ["1", "e1-1"]
    assert recs[0].event_id == "e1:0" and recs[0].updated_at == datetime(2024, 2, 1, tzinfo=UTC)
    assert recs[1].parse_error and recs[1].updated_at == ev.occurred_at
    single = src.records_from_event(WebhookEvent(event_id="e2", entity="customers",
                                                 occurred_at=datetime(2024, 1, 1, tzinfo=UTC),
                                                 data={"id": 7, "updated_at": "not a date"}))
    assert single[0].event_id == "e2" and single[0].updated_at == datetime(2024, 1, 1, tzinfo=UTC)
    assert run(src.list_entities())[0].name == "customers"

    async def pull():
        async for _ in src.fetch("customers", None, 10):
            pass

    with pytest.raises(ConfigurationError, match="push-only"):
        run(pull())


# --- context, logging, metrics, redaction -----------------------------------------------------

def test_tenant_scope_binds_and_restores():
    assert get_tenant_context() is None
    ctx = TenantContext(tenant_id="acme", actor_id="u1")
    with tenant_scope(ctx):
        assert get_tenant_context() is ctx and get_correlation_id() == ctx.correlation_id
    assert get_tenant_context() is None


def test_json_logging_attaches_context_and_redacts(capsys):
    configure_json_logging("INFO")
    log = logging.getLogger("t.json")
    with tenant_scope(TenantContext(tenant_id="acme")):
        log_event(log, "connected token=abc123secret", api_key="k-999", user="bob")
        try:
            raise ValueError("boom")
        except ValueError:
            log.exception("failed")
    lines = [json.loads(x) for x in capsys.readouterr().out.strip().splitlines()]
    assert lines[0]["tenant_id"] == "acme" and lines[0]["api_key"] == REDACTED and lines[0]["user"] == "bob"
    assert "abc123secret" not in lines[0]["msg"]
    assert lines[1]["exc_type"] == "ValueError"
    logging.getLogger().handlers = []


def test_redacting_filter_scrubs_args_and_fields():
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "auth %s", ({"password": "p"},), None)
    rec.fields = {"token": "t", "ok": 1}
    assert RedactingFilter().filter(rec)
    assert rec.args[0]["password"] == REDACTED and rec.fields == {"token": REDACTED, "ok": 1}
    assert redact({"password": ""}) == {"password": ""}       # empty values stay visible as empty
    assert redact(("a", {"secret": "s"})) == ["a", {"secret": REDACTED}]
    assert JsonFormatter().format(logging.LogRecord("y", logging.WARNING, __file__, 1, "plain", None, None))


def test_metrics_hooks():
    m = InMemoryMetrics()
    m.increment("jobs", status="ok")
    m.increment("jobs", 2, status="ok")
    m.observe("latency", 0.5, path="/x")
    assert m.counters[("jobs", (("status", "ok"),))] == 3 and m.observations == [("latency", 0.5, {"path": "/x"})]
    NoopMetrics().increment("x")
    NoopMetrics().observe("x", 1)


# --- validation types and JSON Schema ---------------------------------------------------------

@pytest.mark.parametrize("ftype,good,bad", [
    ("string", "x", 1), ("integer", 3, True), ("number", Decimal("1.5"), "1"), ("decimal", "12.30", "abc"),
    ("decimal", 5, 1.5), ("boolean", False, "yes"), ("date", date(2024, 1, 1), datetime(2024, 1, 1)),
    ("date", "2024-01-31", "2024-13-01"), ("datetime", "2024-01-01T10:00:00", "nope"),
    ("datetime", datetime(2024, 1, 1), 5), ("object", {}, []), ("array", [], {}), ("any", None, None),
])
def test_type_checks(ftype, good, bad):
    v = RuleValidator([FieldSpec(name="f", type=ftype)])
    assert v.validate({"f": good}).valid
    if ftype != "any":
        assert not v.validate({"f": bad}).valid


def test_json_schema_export_covers_every_rule_kind():
    fields = [FieldSpec(name="name", required=True, description="Full name",
                        rules=[Rule(kind="min_length", value=2), Rule(kind="max_length", value=50)]),
              FieldSpec(name="age", type="integer", rules=[Rule(kind="min", value=0), Rule(kind="max", value=150)]),
              FieldSpec(name="tier", rules=[Rule(kind="one_of", value=["a", "b"])]),
              FieldSpec(name="contact.email", required=True, rules=[Rule(kind="email")]),
              FieldSpec(name="code", rules=[Rule(kind="pattern", value="^[A-Z]+$")]),
              FieldSpec(name="born", type="date"), FieldSpec(name="seen", type="datetime")]
    s = field_specs_to_json_schema(fields, title="Person")
    p = s["properties"]
    assert s["title"] == "Person" and s["required"] == ["name"]
    assert p["name"] == {"type": "string", "minLength": 2, "maxLength": 50, "description": "Full name"}
    assert p["age"]["minimum"] == 0 and p["age"]["maximum"] == 150 and p["tier"]["enum"] == ["a", "b"]
    assert p["contact"]["properties"]["email"]["format"] == "email" and p["contact"]["required"] == ["email"]
    assert p["code"]["pattern"] == "^[A-Z]+$" and p["born"]["format"] == "date" and p["seen"]["format"] == "date-time"


# --- canonical ---------------------------------------------------------------------------------

def test_canonical_record_and_schema_registry():
    eid = ExternalId(system="crm", id="42", namespace="customers")
    assert eid.key() == "crm:customers:42" and ExternalId(system="s", id="1").key() == "s:-:1"
    rec = CanonicalRecord(tenant_id="t", entity_type="customer", external_id=eid,
                          provenance=Provenance(connector_type="csv_file"), payload={"b": 1, "a": 2})
    assert rec.content_hash() == CanonicalRecord(**{**rec.model_dump(), "payload": {"a": 2, "b": 1}}).content_hash()

    reg = EntitySchemaRegistry()
    v1 = reg.register(EntitySchema(entity_type="customer", version=1,
                                   fields=[FieldSpec(name="email", required=True)]))
    reg.register(EntitySchema(entity_type="customer", version=2, fields=[FieldSpec(name="id", required=True)]))
    with pytest.raises(ValueError):
        reg.register(v1)
    assert reg.get("customer").version == 2 and reg.get("customer", 1) is v1
    with pytest.raises(KeyError):
        reg.get("unknown")
    assert [s.version for s in reg.list()] == [1, 2]
    assert not v1.validate_payload({}).valid and v1.json_schema()["required"] == ["email"]

    from pydantic import BaseModel

    class Customer(BaseModel):
        email: str

    typed = EntitySchema(entity_type="typed", pydantic_model=Customer)
    assert "email" in typed.json_schema()["properties"]
    assert typed.validate_payload({"email": "a@b.c"}).valid and not typed.validate_payload({}).valid


# --- REST connector discovery, health, listing ---------------------------------------------

def rt(handler):
    return ConnectorRuntime(tenant=TenantContext(tenant_id="t1"),
                            http_client_factory=lambda p, t: httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_rest_source_discovers_fields_and_reports_health():
    def handler(req):
        if req.url.path == "/health":
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"data": [{"id": 1, "name": "A", "addr": {"city": "X"}}]})

    src = RestSourceConnector({"base_url": "https://api.example.com", "health_path": "/health",
                               "endpoints": [{"entity": "items", "path": "/items"}]}, rt(handler))
    ents = run(src.list_entities())
    assert ents[0].name == "items" and {f.path for f in ents[0].fields} >= {"id", "name", "addr.city"}
    assert run(src.health_check()).status == HealthStatus.HEALTHY
    down = RestSourceConnector({"base_url": "https://api.example.com",
                                "endpoints": [{"entity": "items", "path": "/items"}]},
                               rt(lambda r: httpx.Response(503)))
    report = run(down.health_check())
    assert report.status == HealthStatus.UNHEALTHY and "503" in report.message
    with pytest.raises(ConfigurationError):
        run(src.sample("nope"))


def test_rest_target_post_upsert_and_paginated_listing():
    rows = [{"id": i, "key": f"k{i}", "updated_at": "2024-01-01T00:00:00Z"} for i in range(250)]
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path, dict(req.url.params)))
        if req.method == "POST":
            return httpx.Response(200, json={"id": "x1", "result": "unchanged"})
        off, lim = int(req.url.params["offset"]), int(req.url.params["limit"])
        return httpx.Response(200, json={"data": rows[off:off + lim]})

    tgt = RestTargetConnector({"base_url": "https://crm.example.com", "idempotency_header": None,
                               "entities": [{"entity": "customers", "path": "/customers",
                                             "upsert_method": "POST"}]}, rt(handler))
    res = run(tgt.upsert("customers", "k1", {"a": 1}, idempotency_key="ignored"))
    assert res.operation == "unchanged" and res.target_id == "x1"
    assert seen[0][0] == "POST" and seen[0][1] == "/customers"
    listed = run(tgt.list_records("customers", limit=1000))
    assert len(listed) == 250 and listed[0].key == "k0" and listed[0].updated_at is not None
    assert len(run(tgt.list_records("customers", limit=10))) == 10


# --- CSV edge cases ---------------------------------------------------------------------------

def test_csv_without_header_max_rows_and_sniffing(tmp_path):
    store = LocalObjectStore(str(tmp_path))
    key, _, _ = store.put("t1", io.BytesIO(b"1;Ann\n2;Bob\n3;Cy\n"), suffix=".csv")
    runtime = ConnectorRuntime(tenant=TenantContext(tenant_id="t1"), object_store=store)
    src = CsvSourceConnector({"file_key": key, "id_column": "id", "has_header": False, "delimiter": ";",
                              "column_names": ["id", "name"], "max_rows": 2}, runtime)
    recs = run(src.sample("records", 10))
    assert [(r.external_id, r.data["name"]) for r in recs] == [("1", "Ann"), ("2", "Bob")]
    with pytest.raises(ConfigurationError, match="column_names"):
        run(CsvSourceConnector({"file_key": key, "id_column": "id", "has_header": False}, runtime).sample("r"))
    assert run(src.health_check()).status == HealthStatus.HEALTHY
    hint = sniff_csv(b"a;b;c\n1;2;3\n4;5;6\n")
    assert hint["delimiter"] == ";"
