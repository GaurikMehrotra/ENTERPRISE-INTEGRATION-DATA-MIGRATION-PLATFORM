"""Connector contracts and lifecycle.

A connector type is a class with a :class:`ConnectorSpec` (name, kind, config model,
capabilities). Instances receive a validated config and a :class:`ConnectorRuntime`
holding everything environment-specific (tenant, auth provider, HTTP client factory,
URL policy, object store, event/metric hooks). Connectors never read app settings,
databases or secrets directly.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, ClassVar, Literal

import httpx
from pydantic import BaseModel, Field

from ..context import TenantContext
from ..observability import EventListener, LifecycleEvent, LifecycleEventType, MetricsHook, NoopMetrics
from ..security.credentials import AuthProvider, NoAuth
from ..security.url_policy import UrlPolicy, build_guarded_client
from ..storage import ObjectStore
from ..sync.primitives import Cursor


class ConnectorKind(StrEnum):
    SOURCE = "source"
    TARGET = "target"


class Capability(StrEnum):
    READ = "read"
    WRITE = "write"
    INCREMENTAL = "incremental"
    PAGINATION = "pagination"
    UPSERT = "upsert"
    LOOKUP = "lookup"                     # get a single record by key
    LIST = "list"                         # enumerate target records (reconciliation)
    IDEMPOTENCY_KEYS = "idempotency_keys"  # target honours Idempotency-Key header
    SCHEMA_DISCOVERY = "schema_discovery"
    WEBHOOKS = "webhooks"
    FILE_UPLOAD = "file_upload"


class AuthType(StrEnum):
    NONE = "none"
    API_KEY = "api_key"
    OAUTH2_CLIENT_CREDENTIALS = "oauth2_client_credentials"
    OAUTH2_REFRESH_TOKEN = "oauth2_refresh_token"  # noqa: S105 - auth type name, not a secret
    BASIC = "basic"
    HMAC = "hmac_secret"


@dataclass(frozen=True)
class ConnectorSpec:
    type: str
    display_name: str
    kind: ConnectorKind
    config_model: type[BaseModel]
    capabilities: frozenset[Capability]
    auth_types: frozenset[AuthType] = frozenset({AuthType.NONE})
    description: str = ""
    is_demo: bool = False

    def describe(self) -> dict[str, Any]:
        return {
            "type": self.type, "display_name": self.display_name, "kind": self.kind.value,
            "capabilities": sorted(c.value for c in self.capabilities),
            "auth_types": sorted(a.value for a in self.auth_types),
            "description": self.description, "is_demo": self.is_demo,
            "config_schema": self.config_model.model_json_schema(),
        }


class HealthStatus(StrEnum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"


class HealthReport(BaseModel):
    status: HealthStatus
    message: str = ""
    latency_ms: float | None = None
    checked_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    details: dict[str, Any] = Field(default_factory=dict)


class FieldDescriptor(BaseModel):
    path: str
    type: str = "string"
    sample: Any = None
    nullable: bool = True


class EntityDescriptor(BaseModel):
    name: str
    description: str = ""
    supports_incremental: bool = False
    fields: list[FieldDescriptor] = Field(default_factory=list)


class RawRecord(BaseModel):
    """A record as read from a source, before mapping."""

    external_id: str
    data: dict[str, Any]
    source_ref: str
    updated_at: datetime | None = None
    event_id: str | None = None
    parse_error: str | None = None   # set for malformed rows (record is quarantined)


class SourcePage(BaseModel):
    records: list[RawRecord]
    cursor: Cursor | None             # resume point *after* this page
    has_more: bool


class TargetRecord(BaseModel):
    key: str
    data: dict[str, Any]
    updated_at: datetime | None = None
    version: str | None = None


class WriteResult(BaseModel):
    key: str
    operation: Literal["created", "updated", "unchanged"]
    target_id: str | None = None
    status_code: int | None = None
    replayed: bool = False            # target reported an idempotent replay of an earlier write


@dataclass
class ConnectorRuntime:
    tenant: TenantContext
    connector_id: str | None = None
    auth: AuthProvider = field(default_factory=NoAuth)
    url_policy: UrlPolicy = field(default_factory=UrlPolicy)
    object_store: ObjectStore | None = None
    sqlite_root: str | None = None              # directory that SQLite sources may read from
    metrics: MetricsHook = field(default_factory=NoopMetrics)
    listeners: list[EventListener] = field(default_factory=list)
    http_client_factory: Callable[[UrlPolicy, float], httpx.AsyncClient] | None = None

    def make_http_client(self, timeout: float) -> httpx.AsyncClient:
        if self.http_client_factory:
            return self.http_client_factory(self.url_policy, timeout)
        return build_guarded_client(self.url_policy, timeout=timeout)


class Connector(ABC):
    spec: ClassVar[ConnectorSpec]

    def __init__(self, config: BaseModel | dict[str, Any], runtime: ConnectorRuntime) -> None:
        self.config = config if isinstance(config, BaseModel) else self.spec.config_model.model_validate(config)
        self.runtime = runtime
        self._opened = False

    # lifecycle ---------------------------------------------------------
    async def open(self) -> None:
        self._opened = True
        await self.emit(LifecycleEventType.OPENED)

    async def close(self) -> None:
        self._opened = False
        await self.emit(LifecycleEventType.CLOSED)

    async def __aenter__(self) -> Connector:
        await self.open()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    async def emit(self, type_: LifecycleEventType, **detail: Any) -> None:
        ev = LifecycleEvent(type=type_, connector_type=self.spec.type, connector_id=self.runtime.connector_id,
                            tenant_id=self.runtime.tenant.tenant_id, detail=detail)
        for listener in self.runtime.listeners:
            await listener(ev)

    async def health_check(self) -> HealthReport:
        """Default: measure :meth:`_probe`. Override ``_probe`` for a cheap connectivity check."""
        start = time.perf_counter()
        try:
            msg = await self._probe()
            report = HealthReport(status=HealthStatus.HEALTHY, message=msg or "OK",
                                  latency_ms=round((time.perf_counter() - start) * 1000, 1))
        except Exception as exc:  # noqa: BLE001
            from ..errors import classify_exception

            err = classify_exception(exc)
            report = HealthReport(status=HealthStatus.UNHEALTHY, message=err.safe_message,
                                  latency_ms=round((time.perf_counter() - start) * 1000, 1),
                                  details={"category": err.category.value})
        await self.emit(LifecycleEventType.HEALTH_CHECKED, status=report.status.value)
        return report

    async def _probe(self) -> str | None:
        return None

    def capabilities(self) -> frozenset[Capability]:
        return self.spec.capabilities


class SourceConnector(Connector):
    @abstractmethod
    async def list_entities(self) -> list[EntityDescriptor]: ...

    @abstractmethod
    def fetch(self, entity: str, cursor: Cursor | None, batch_size: int) -> AsyncIterator[SourcePage]:
        """Yield pages starting *after* ``cursor``. Must be deterministic for a given cursor."""

    async def sample(self, entity: str, limit: int = 20) -> list[RawRecord]:
        out: list[RawRecord] = []
        async for page in self.fetch(entity, None, min(limit, 100)):
            out.extend(page.records)
            if len(out) >= limit or not page.has_more:
                break
        return out[:limit]


class TargetConnector(Connector):
    @abstractmethod
    async def get(self, entity: str, key: str) -> TargetRecord | None: ...

    @abstractmethod
    async def upsert(self, entity: str, key: str, payload: dict[str, Any], *,
                     idempotency_key: str | None = None) -> WriteResult: ...

    async def list_records(self, entity: str, limit: int = 1000) -> list[TargetRecord]:
        raise NotImplementedError


ProgressCallback = Callable[[str, dict[str, Any]], Awaitable[None]]
