"""Generic REST API source and target connectors."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from ...errors import ConfigurationError, PermanentError
from ...paths import MISSING, flatten_paths, get_path
from ...sync.primitives import Cursor
from ..base import (
    AuthType,
    Capability,
    ConnectorKind,
    ConnectorSpec,
    EntityDescriptor,
    FieldDescriptor,
    RawRecord,
    SourceConnector,
    SourcePage,
    TargetConnector,
    TargetRecord,
    WriteResult,
)
from ..http import HttpConnectorMixin
from ..pagination import NoPagination, PageNumberPagination, PaginationStrategy
from ..registry import register_connector

_HTTP_AUTH = frozenset({AuthType.NONE, AuthType.API_KEY, AuthType.OAUTH2_CLIENT_CREDENTIALS,
                        AuthType.OAUTH2_REFRESH_TOKEN, AuthType.BASIC})


def _ts(v: Any) -> datetime | None:
    if v in (None, "") or v is MISSING:
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _check_headers(v: dict[str, str]) -> dict[str, str]:
    from ...security.redaction import is_sensitive_key

    for k in v:
        if is_sensitive_key(k):
            raise ValueError(f"Header '{k}' looks like a secret; store it as a credential instead")
    return v


class RestEndpoint(BaseModel):
    entity: str = Field(pattern=r"^[a-z][a-z0-9_]{0,48}$")
    path: str = Field(pattern=r"^/[A-Za-z0-9/_\-.{}]*$", max_length=200)
    records_path: str | None = Field(default="data", description="Path to the list of records in the response")
    id_field: str = "id"
    updated_at_field: str | None = None
    incremental_param: str | None = Field(default=None, description="Query param receiving the high-watermark")


class RestSourceConfig(BaseModel):
    base_url: str = Field(max_length=500)
    endpoints: list[RestEndpoint] = Field(min_length=1, max_length=50)
    pagination: PaginationStrategy = Field(default_factory=PageNumberPagination)
    page_size: int = Field(default=100, ge=1, le=1000)
    timeout_seconds: float = Field(default=20, gt=0, le=120)
    rate_limit_per_second: float | None = Field(default=None, gt=0, le=1000)
    static_headers: dict[str, str] = Field(default_factory=dict)
    health_path: str | None = Field(default=None, pattern=r"^/[A-Za-z0-9/_\-.]*$")

    @field_validator("static_headers")
    @classmethod
    def _hdr(cls, v: dict[str, str]) -> dict[str, str]:
        return _check_headers(v)


@register_connector
class RestSourceConnector(HttpConnectorMixin, SourceConnector):
    spec = ConnectorSpec(
        type="rest_api_source", display_name="REST API (Source)", kind=ConnectorKind.SOURCE,
        config_model=RestSourceConfig, auth_types=_HTTP_AUTH,
        capabilities=frozenset({Capability.READ, Capability.PAGINATION, Capability.INCREMENTAL,
                                Capability.SCHEMA_DISCOVERY}),
        description="Paginated JSON HTTP APIs with API-key or OAuth2 authentication.",
    )
    config: RestSourceConfig

    async def open(self) -> None:
        await self._http_open()
        await super().open()

    async def close(self) -> None:
        await self._http_close()
        await super().close()

    def _endpoint(self, entity: str) -> RestEndpoint:
        for e in self.config.endpoints:
            if e.entity == entity:
                return e
        raise ConfigurationError(f"Entity '{entity}' is not configured")

    async def _probe(self) -> str | None:
        path = self.config.health_path or self.config.endpoints[0].path
        params = {} if self.config.health_path else self.config.pagination.first(None, 1)
        await self.request("GET", path, params=params)
        return "Endpoint reachable and authenticated"

    async def list_entities(self) -> list[EntityDescriptor]:
        out = []
        for e in self.config.endpoints:
            sample = await self.sample(e.entity, 5)
            fields: dict[str, FieldDescriptor] = {}
            for r in sample:
                for p, v in flatten_paths(r.data).items():
                    fields.setdefault(p, FieldDescriptor(path=p, type=type(v).__name__, sample=v))
            out.append(EntityDescriptor(name=e.entity, description=f"GET {e.path}",
                                        supports_incremental=bool(e.incremental_param), fields=list(fields.values())))
        return out

    async def fetch(self, entity: str, cursor: Cursor | None, batch_size: int) -> AsyncIterator[SourcePage]:
        e = self._endpoint(entity)
        pg = self.config.pagination
        size = min(batch_size, self.config.page_size)
        hw = cursor.high_watermark if cursor else None
        page_cursor = cursor if cursor and cursor.kind != "timestamp" else None
        params: dict[str, Any] | None = pg.first(page_cursor, size)
        if e.incremental_param and hw:
            params[e.incremental_param] = hw
        prev_body: bytes | None = None
        while params is not None:
            resp = await self.request("GET", e.path, params=params)
            if resp is None:
                raise PermanentError("Source returned no response")
            if prev_body is not None and resp.content == prev_body:
                # A server that ignores the paging parameters would otherwise be read forever.
                raise PermanentError("Source returned the same page twice; check the pagination settings")
            prev_body = resp.content
            try:
                body = resp.json()
            except ValueError:
                raise PermanentError("Source returned a non-JSON response") from None
            items = body if e.records_path is None else get_path(body, e.records_path)
            if items is MISSING or not isinstance(items, list):
                raise PermanentError(f"Response has no record list at '{e.records_path}'")
            records = []
            for i, item in enumerate(items):
                if not isinstance(item, dict):
                    records.append(RawRecord(external_id=f"item-{i}", data={}, source_ref=f"GET {e.path} item {i}",
                                             parse_error="Record is not a JSON object"))
                    continue
                rid = get_path(item, e.id_field)
                upd = get_path(item, e.updated_at_field) if e.updated_at_field else None
                records.append(RawRecord(
                    external_id=str(rid) if rid not in (MISSING, None, "") else f"item-{i}",
                    data=item, updated_at=_ts(upd),
                    parse_error=None if rid not in (MISSING, None, "") else f"Missing id field '{e.id_field}'",
                    source_ref=f"GET {e.path}?{'&'.join(f'{k}={v}' for k, v in params.items())}#{i}",
                ))
                if upd not in (None, MISSING) and (hw is None or str(upd) > hw):
                    hw = str(upd)
            nxt_cursor, params = pg.next(page_cursor, body, len(items), size)
            page_cursor = nxt_cursor
            if params is not None and e.incremental_param and cursor and cursor.high_watermark:
                params[e.incremental_param] = cursor.high_watermark
            out_cursor = (nxt_cursor or Cursor(kind="timestamp")).advanced(high_watermark=hw)
            yield SourcePage(records=records, cursor=out_cursor, has_more=params is not None)
            if isinstance(pg, NoPagination):
                return


class RestTargetEntity(BaseModel):
    entity: str = Field(pattern=r"^[a-z][a-z0-9_]{0,48}$")
    path: str = Field(pattern=r"^/[A-Za-z0-9/_\-.]*$", description="Collection path, e.g. /customers")
    upsert_method: Literal["PUT_BY_KEY", "POST"] = "PUT_BY_KEY"
    record_path: str | None = Field(default=None, description="Path to the record object in GET responses")
    updated_at_field: str | None = "updated_at"
    list_records_path: str | None = "data"


class RestTargetConfig(BaseModel):
    base_url: str = Field(max_length=500)
    entities: list[RestTargetEntity] = Field(min_length=1, max_length=50)
    idempotency_header: str | None = Field(default="Idempotency-Key", pattern=r"^[A-Za-z0-9-]{1,64}$")
    timeout_seconds: float = Field(default=20, gt=0, le=120)
    rate_limit_per_second: float | None = Field(default=None, gt=0, le=1000)
    static_headers: dict[str, str] = Field(default_factory=dict)
    health_path: str | None = Field(default=None, pattern=r"^/[A-Za-z0-9/_\-.]*$")

    @field_validator("static_headers")
    @classmethod
    def _hdr(cls, v: dict[str, str]) -> dict[str, str]:
        return _check_headers(v)


@register_connector
class RestTargetConnector(HttpConnectorMixin, TargetConnector):
    spec = ConnectorSpec(
        type="rest_api_target", display_name="REST API (Target)", kind=ConnectorKind.TARGET,
        config_model=RestTargetConfig, auth_types=_HTTP_AUTH,
        capabilities=frozenset({Capability.WRITE, Capability.UPSERT, Capability.LOOKUP, Capability.LIST,
                                Capability.IDEMPOTENCY_KEYS}),
        description="Create/update records in a JSON HTTP API with idempotency keys and safe retries.",
    )
    config: RestTargetConfig

    async def open(self) -> None:
        await self._http_open()
        await super().open()

    async def close(self) -> None:
        await self._http_close()
        await super().close()

    def _entity(self, entity: str) -> RestTargetEntity:
        for e in self.config.entities:
            if e.entity == entity:
                return e
        raise ConfigurationError(f"Target entity '{entity}' is not configured")

    @staticmethod
    def _key_segment(key: str) -> str:
        from urllib.parse import quote

        if not key or len(key) > 200:
            raise PermanentError("Record key is empty or too long")
        return quote(key, safe="")

    async def _probe(self) -> str | None:
        e = self.config.entities[0]
        await self.request("GET", self.config.health_path or e.path, params={"limit": 1})
        return "Target reachable and authenticated"

    async def get(self, entity: str, key: str) -> TargetRecord | None:
        e = self._entity(entity)
        resp = await self.request("GET", f"{e.path.rstrip('/')}/{self._key_segment(key)}", allow_404=True)
        if resp is None:
            return None
        body = resp.json()
        data = body if e.record_path is None else get_path(body, e.record_path)
        if not isinstance(data, dict):
            raise PermanentError("Target returned an unexpected record shape")
        upd = get_path(data, e.updated_at_field) if e.updated_at_field else None
        return TargetRecord(key=key, data=data, updated_at=_ts(upd), version=resp.headers.get("ETag"))

    async def upsert(self, entity: str, key: str, payload: dict[str, Any], *,
                     idempotency_key: str | None = None) -> WriteResult:
        e = self._entity(entity)
        headers = {}
        if idempotency_key and self.config.idempotency_header:
            headers[self.config.idempotency_header] = idempotency_key
        if e.upsert_method == "PUT_BY_KEY":
            resp = await self.request("PUT", f"{e.path.rstrip('/')}/{self._key_segment(key)}", json=payload,
                                      headers=headers)
        else:
            resp = await self.request("POST", e.path, json=payload, headers=headers)
        if resp is None:
            raise PermanentError("Target returned no response")
        op: Literal["created", "updated", "unchanged"] = "created" if resp.status_code == 201 else "updated"
        target_id = None
        try:
            body = resp.json()
            if isinstance(body, dict):
                rec = body if e.record_path is None else get_path(body, e.record_path)
                if isinstance(rec, dict):
                    target_id = str(rec.get("id")) if rec.get("id") is not None else None
                if body.get("result") in ("created", "updated", "unchanged"):
                    op = body["result"]
        except ValueError:
            pass
        return WriteResult(key=key, operation=op, target_id=target_id, status_code=resp.status_code,
                           replayed=resp.headers.get("Idempotent-Replayed", "").lower() == "true")

    async def list_records(self, entity: str, limit: int = 1000) -> list[TargetRecord]:
        e = self._entity(entity)
        out: list[TargetRecord] = []
        offset = 0
        while len(out) < limit:
            resp = await self.request("GET", e.path, params={"offset": offset, "limit": 200})
            if resp is None:
                raise PermanentError("Target returned no response")
            body = resp.json()
            items = body if e.list_records_path is None else get_path(body, e.list_records_path)
            if not isinstance(items, list) or not items:
                break
            for it in items:
                if isinstance(it, dict):
                    out.append(TargetRecord(key=str(it.get("key") or it.get("id")), data=it,
                                            updated_at=_ts(it.get(e.updated_at_field or "")) if e.updated_at_field else None))
            offset += len(items)
            if len(items) < 200:
                break
        return out[:limit]


class DemoTargetConfig(BaseModel):
    base_url: str = Field(default="http://localhost:8100/crm", max_length=500)
    entity: str = Field(default="customers", pattern=r"^[a-z][a-z0-9_]{0,48}$")
    timeout_seconds: float = Field(default=10, gt=0, le=60)
    rate_limit_per_second: float | None = None


@register_connector
class DemoCrmTargetConnector(RestTargetConnector):
    """The simulated CRM bundled with the platform (``demo_systems`` service). It persists
    records, honours idempotency keys and can simulate 429s and 5xx failures."""

    spec = ConnectorSpec(
        type="demo_crm_target", display_name="Demo CRM (Simulated Target)", kind=ConnectorKind.TARGET,
        config_model=DemoTargetConfig, auth_types=frozenset({AuthType.API_KEY, AuthType.NONE}),
        capabilities=frozenset({Capability.WRITE, Capability.UPSERT, Capability.LOOKUP, Capability.LIST,
                                Capability.IDEMPOTENCY_KEYS}),
        description="DEMO: local simulated CRM with real persistence, rate limits and failure injection.",
        is_demo=True,
    )

    def __init__(self, config: Any, runtime: Any) -> None:
        demo = config if isinstance(config, DemoTargetConfig) else DemoTargetConfig.model_validate(config)
        rest = RestTargetConfig(
            base_url=demo.base_url, timeout_seconds=demo.timeout_seconds,
            rate_limit_per_second=demo.rate_limit_per_second, health_path="/health",
            entities=[RestTargetEntity(entity=demo.entity, path=f"/{demo.entity}", record_path="record",
                                       list_records_path="data")],
        )
        super().__init__(rest, runtime)
        self.demo_config = demo
