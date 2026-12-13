"""Built-in connectors: CSV, legacy SQLite and REST (HTTP mocked with httpx.MockTransport)."""
import io
import json
import shutil
from pathlib import Path

import httpx
import pytest
from conftest import run

from integration_core import (
    AuthenticationError,
    ConfigurationError,
    PermanentError,
    RateLimitedError,
    SecurityViolation,
    TransientError,
)
from integration_core.connectors.base import ConnectorKind, ConnectorRuntime
from integration_core.connectors.builtin.csv_source import CsvSourceConnector
from integration_core.connectors.builtin.rest import RestSourceConnector, RestTargetConnector
from integration_core.connectors.builtin.sqlite_source import SqliteSourceConnector
from integration_core.connectors.registry import ConnectorRegistry, default_connector_registry
from integration_core.context import TenantContext
from integration_core.storage import LocalObjectStore

SAMPLE = Path(__file__).resolve().parents[3] / "sample_data"


def rt(tenant="t1", **kw):
    return ConnectorRuntime(tenant=TenantContext(tenant_id=tenant), **kw)


async def collect(src, entity, batch, cursor=None):
    pages = []
    async for p in src.fetch(entity, cursor, batch):
        pages.append(p)
    return pages


# --- CSV ---------------------------------------------------------------------------------

@pytest.fixture
def store(tmp_path):
    return LocalObjectStore(str(tmp_path / "objects"))


def put_csv(store, text, tenant="t1"):
    key, _, _ = store.put(tenant, io.BytesIO(text.encode()), suffix=".csv")
    return key


CSV = "id,name,updated\n1,Ann,2024-01-01\n2,Bob,2024-01-02\n\n3,Cy,extra,cols\n,NoId,2024-01-03\n4,Di,2024-01-04\n"


def test_csv_reads_rows_and_flags_malformed_rows(store):
    key = put_csv(store, CSV)
    src = CsvSourceConnector({"file_key": key, "id_column": "id", "updated_at_column": "updated"},
                             rt(object_store=store))
    pages = run(collect(src, "records", 2))
    recs = [r for p in pages for r in p.records]
    assert [r.external_id for r in recs] == ["1", "2", "3", "row-4", "4"]   # blank line skipped
    assert recs[0].data == {"id": "1", "name": "Ann", "updated": "2024-01-01"} and recs[0].parse_error is None
    assert recs[0].updated_at is not None
    assert "Expected 3 columns" in recs[2].parse_error
    assert "Missing identifier" in recs[3].parse_error
    assert pages[-1].has_more is False and all(p.has_more for p in pages[:-1])


def test_csv_resumes_from_offset_cursor(store):
    key = put_csv(store, CSV)
    src = CsvSourceConnector({"file_key": key, "id_column": "id"}, rt(object_store=store))
    first = run(collect(src, "records", 2))[0]
    rest = run(collect(src, "records", 100, first.cursor))
    assert [r.external_id for p in rest for r in p.records] == ["3", "row-4", "4"]


def test_csv_configuration_errors(store):
    key = put_csv(store, "a,a\n1,2\n")
    with pytest.raises(ConfigurationError, match="duplicate"):
        run(collect(CsvSourceConnector({"file_key": key, "id_column": "a"}, rt(object_store=store)), "records", 10))
    key = put_csv(store, "x,y\n1,2\n")
    with pytest.raises(ConfigurationError, match="not found"):
        run(collect(CsvSourceConnector({"file_key": key, "id_column": "id"}, rt(object_store=store)), "records", 10))
    with pytest.raises(ConfigurationError, match="object store"):
        run(collect(CsvSourceConnector({"file_key": key, "id_column": "x"}, rt()), "records", 10))


def test_csv_cannot_read_another_tenants_file(store):
    key = put_csv(store, CSV, tenant="t1")
    src = CsvSourceConnector({"file_key": key, "id_column": "id"}, rt("t2", object_store=store))
    with pytest.raises(Exception) as ei:
        run(collect(src, "records", 10))
    assert not isinstance(ei.value, AssertionError)


def test_csv_wrong_encoding_gives_actionable_error(store):
    key, _, _ = store.put("t1", io.BytesIO(b"id,n\n1,ok\n2,\xff\xfe\n"), suffix=".csv")
    src = CsvSourceConnector({"file_key": key, "id_column": "id", "encoding": "utf-8"}, rt(object_store=store))
    with pytest.raises(ConfigurationError, match="not valid utf-8; choose another encoding"):
        run(collect(src, "records", 10))
    latin = CsvSourceConnector({"file_key": key, "id_column": "id", "encoding": "latin-1"}, rt(object_store=store))
    assert [r.external_id for p in run(collect(latin, "records", 10)) for r in p.records] == ["1", "2"]


# --- SQLite ------------------------------------------------------------------------------

@pytest.fixture
def sqlite_root(tmp_path):
    root = tmp_path / "sqlite"
    root.mkdir()
    shutil.copy(SAMPLE / "legacy_erp.sqlite", root / "legacy_erp.sqlite")
    return str(root)


def erp(root, **table):
    spec = {"entity": "customers", "table": "CUST_MASTER", "id_column": "CUST_NO", **table}
    return SqliteSourceConnector({"database": "legacy_erp.sqlite", "tables": [spec]}, rt(sqlite_root=root))


def test_sqlite_chunked_read_and_cursor_resume(sqlite_root):
    pages = run(collect(erp(sqlite_root), "customers", 25))
    assert [len(p.records) for p in pages] == [25, 25, 10]
    ids = [r.external_id for p in pages for r in p.records]
    assert len(ids) == len(set(ids)) == 60
    resumed = run(collect(erp(sqlite_root), "customers", 100, pages[0].cursor))
    assert [r.external_id for p in resumed for r in p.records] == ids[25:]


def test_sqlite_incremental_by_updated_at(sqlite_root):
    src = erp(sqlite_root, updated_at_column="LAST_UPD_TS")
    pages = run(collect(src, "customers", 1000))
    assert sum(len(p.records) for p in pages) == 60 and pages[-1].cursor.high_watermark
    again = run(collect(erp(sqlite_root, updated_at_column="LAST_UPD_TS"), "customers", 1000, pages[-1].cursor))
    assert sum(len(p.records) for p in again) == 0


def test_sqlite_is_read_only_and_path_confined(sqlite_root, tmp_path):
    src = erp(sqlite_root)
    with pytest.raises(Exception):
        src._connect().execute("DELETE FROM CUST_MASTER")
    for bad in ("../legacy_erp.sqlite", "/etc/passwd.db", "x.txt"):
        c = SqliteSourceConnector({"database": bad, "tables": [{"entity": "c", "table": "CUST_MASTER",
                                                                 "id_column": "CUST_NO"}]}, rt(sqlite_root=sqlite_root))
        with pytest.raises(SecurityViolation):
            c._db_path()
    with pytest.raises(ConfigurationError, match="not enabled"):
        erp(None)._db_path()


def test_sqlite_rejects_unknown_tables_and_columns(sqlite_root):
    with pytest.raises(ConfigurationError, match="Column"):
        run(collect(erp(sqlite_root, columns=["NOPE"]), "customers", 10))
    with pytest.raises(SecurityViolation):
        run(collect(erp(sqlite_root, table='CUST_MASTER"; DROP TABLE x;--'), "customers", 10))
    with pytest.raises(ConfigurationError, match="not configured"):
        run(collect(erp(sqlite_root), "other", 10))


# --- REST --------------------------------------------------------------------------------

def mock_rt(handler, auth=None):
    kw = {"auth": auth} if auth else {}
    return rt(http_client_factory=lambda policy, timeout: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
              **kw)


SRC_CFG = {"base_url": "https://api.example.com", "page_size": 2,
           "endpoints": [{"entity": "items", "path": "/items", "updated_at_field": "u"}]}


def test_rest_source_paginates_until_short_page():
    data = [{"id": i, "u": f"2024-01-0{i}"} for i in range(1, 6)]
    seen = []

    def handler(req):
        page, size = int(req.url.params["page"]), int(req.url.params["page_size"])
        seen.append(page)
        return httpx.Response(200, json={"data": data[(page - 1) * size: page * size]})

    pages = run(collect(RestSourceConnector(SRC_CFG, mock_rt(handler)), "items", 100))
    assert seen == [1, 2, 3]
    assert [r.external_id for p in pages for r in p.records] == ["1", "2", "3", "4", "5"]
    assert pages[-1].has_more is False and pages[-1].cursor.high_watermark == "2024-01-05"


def test_rest_source_flags_bad_items_and_shapes():
    body = {"data": [{"id": 1}, "junk"]}

    def handler(req):
        return httpx.Response(200, json=body if req.url.params["page"] == "1" else {"data": []})

    pages = run(collect(RestSourceConnector(SRC_CFG, mock_rt(handler)), "items", 100))
    recs = pages[0].records
    assert recs[1].parse_error == "Record is not a JSON object"
    body2 = {"data": [{"name": "no id"}]}
    recs2 = run(collect(RestSourceConnector(SRC_CFG, mock_rt(lambda r: httpx.Response(200, json=body2))), "items", 9))
    assert recs2[0].records[0].external_id == "item-0" and "Missing id field" in recs2[0].records[0].parse_error
    with pytest.raises(PermanentError, match="no record list"):
        run(collect(RestSourceConnector(SRC_CFG, mock_rt(lambda r: httpx.Response(200, json={"x": 1}))), "items", 9))
    with pytest.raises(PermanentError, match="non-JSON"):
        run(collect(RestSourceConnector(SRC_CFG, mock_rt(lambda r: httpx.Response(200, text="<html>"))), "items", 9))


@pytest.mark.parametrize("status,exc", [(429, RateLimitedError), (503, TransientError), (408, TransientError),
                                        (400, PermanentError), (403, AuthenticationError),
                                        (401, AuthenticationError)])
def test_rest_status_classification(status, exc):
    def handler(req):
        return httpx.Response(status, headers={"Retry-After": "7"}, json={"secret_detail": "internal stack"})

    with pytest.raises(exc) as ei:
        run(collect(RestSourceConnector(SRC_CFG, mock_rt(handler)), "items", 10))
    if status == 429:
        assert ei.value.retry_after == 7


class FlakyToken:
    def __init__(self):
        self.token, self.refreshes = "old", 0

    async def apply(self, headers, params):
        headers["Authorization"] = f"Bearer {self.token}"

    async def refresh(self):
        self.refreshes += 1
        self.token = "new"
        return True


def test_rest_refreshes_auth_once_after_401():
    auth = FlakyToken()

    def handler(req):
        if req.headers["Authorization"] != "Bearer new":
            return httpx.Response(401)
        return httpx.Response(200, json={"data": [{"id": 1}]})

    pages = run(collect(RestSourceConnector(SRC_CFG, mock_rt(handler, auth)), "items", 10))
    assert auth.refreshes == 1 and pages[0].records[0].external_id == "1"

    always = FlakyToken()
    with pytest.raises(AuthenticationError):
        run(collect(RestSourceConnector(SRC_CFG, mock_rt(lambda r: httpx.Response(401), always)), "items", 10))
    assert always.refreshes == 1   # refresh is attempted only once, no loop


TGT_CFG = {"base_url": "https://crm.example.com", "entities": [{"entity": "customers", "path": "/customers"}]}


def test_rest_target_upsert_sends_idempotency_key_and_reads_result():
    calls = []

    def handler(req):
        calls.append(req)
        if req.method == "GET":
            return httpx.Response(404)
        return httpx.Response(201, json={"id": "c-9", "result": "created"}, headers={"Idempotent-Replayed": "true"})

    tgt = RestTargetConnector(TGT_CFG, mock_rt(handler))
    assert run(tgt.get("customers", "a/b")) is None
    res = run(tgt.upsert("customers", "K1", {"name": "Ann"}, idempotency_key="idem-1"))
    put = calls[-1]
    assert put.method == "PUT" and put.url.path == "/customers/K1"
    assert put.headers["Idempotency-Key"] == "idem-1" and json.loads(put.content) == {"name": "Ann"}
    assert res.operation == "created" and res.target_id == "c-9" and res.replayed is True
    assert calls[0].url.raw_path == b"/customers/a%2Fb"   # key is encoded as one path segment


def test_rest_source_stops_when_server_ignores_pagination():
    body = {"data": [{"id": 1}, {"id": 2}]}   # same full page whatever "page" is asked for
    with pytest.raises(PermanentError, match="same page twice"):
        run(collect(RestSourceConnector(SRC_CFG, mock_rt(lambda r: httpx.Response(200, json=body))), "items", 10))


@pytest.mark.parametrize("url", ["http://169.254.169.254", "http://127.0.0.1:9", "http://10.0.0.1",
                                 "http://[::1]:9", "file:///etc/passwd", "http://user:pw@example.com"])
def test_rest_default_client_blocks_unsafe_destinations(url):
    # No http_client_factory: the real guarded client (connect-time IP checks) is used.
    with pytest.raises(SecurityViolation):
        run(collect(RestSourceConnector({**SRC_CFG, "base_url": url}, rt()), "items", 10))


# --- registry ----------------------------------------------------------------------------

def test_default_registry_has_builtins_and_validates_config():
    types = {s.type for s in default_connector_registry.specs()}
    assert {"csv_file", "legacy_sql", "rest_api_source", "rest_api_target", "demo_crm_target"} <= types
    assert all(s.kind == ConnectorKind.SOURCE for s in default_connector_registry.specs(ConnectorKind.SOURCE))
    with pytest.raises(Exception):
        default_connector_registry.validate_config("rest_api_source", {"base_url": "x"})
    with pytest.raises(Exception):
        default_connector_registry.get("no_such_type")


def test_registry_rejects_a_second_class_for_the_same_type():
    reg = ConnectorRegistry()
    reg.register(CsvSourceConnector)
    reg.register(CsvSourceConnector)   # re-registering the same class is idempotent

    class Impostor(CsvSourceConnector):
        pass

    with pytest.raises(ValueError, match="already registered"):
        reg.register(Impostor)
