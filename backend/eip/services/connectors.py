"""Build integration_core connectors from database rows (runtime, auth, URL policy, storage)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from integration_core import TenantContext
from integration_core.connectors import (
    Connector,
    ConnectorKind,
    ConnectorRuntime,
    HealthReport,
    default_connector_registry,
)
from integration_core.errors import ConfigurationError
from integration_core.observability import LifecycleEvent, LifecycleEventType
from integration_core.security import (
    CredentialRef,
    UrlPolicy,
    build_auth_provider,
    build_guarded_client,
    validate_url,
)
from integration_core.storage import LocalObjectStore, ObjectStore
from sqlalchemy.ext.asyncio import AsyncSession

from .. import models as m
from ..config import get_settings
from ..metrics import PrometheusMetricsHook
from .credentials import decrypt_credential, persist_rotated_secret

registry = default_connector_registry
registry.load_entry_points()


@lru_cache
def object_store() -> ObjectStore:
    s = get_settings()
    if s.storage_backend == "database":
        from .blob_store import DatabaseObjectStore

        return DatabaseObjectStore()
    return LocalObjectStore(s.storage_root)


@lru_cache
def url_policy() -> UrlPolicy:
    s = get_settings()
    return UrlPolicy.with_dev_hosts(s.dev_allowed_hosts if s.is_dev else [])


def sqlite_root() -> str:
    import os

    return os.path.realpath(get_settings().sqlite_source_root)


def validate_connector_urls(config: dict[str, Any]) -> None:
    """Static SSRF checks at configuration time (connect-time checks happen in the transport)."""
    for key in ("base_url", "token_url"):
        v = config.get(key)
        if isinstance(v, str) and v:
            validate_url(v, url_policy())


class OpEventCollector:
    """Collects connector lifecycle events to persist as operational events."""

    def __init__(self) -> None:
        self.events: list[LifecycleEvent] = []

    async def __call__(self, event: LifecycleEvent) -> None:
        if event.type in (LifecycleEventType.RATE_LIMITED, LifecycleEventType.AUTH_REFRESHED,
                          LifecycleEventType.ERROR):
            self.events.append(event)

    def drain(self, org_id: uuid.UUID, connector_id: uuid.UUID | None, job_id: uuid.UUID | None) -> list[m.OperationalEvent]:
        out = [m.OperationalEvent(org_id=org_id, connector_id=connector_id, job_id=job_id,
                                  kind=e.type.value.split(".", 1)[1], detail=e.detail) for e in self.events]
        self.events.clear()
        return out


@asynccontextmanager
async def open_connector(row: m.Connector, *, collector: OpEventCollector | None = None,
                         actor_id: str | None = None) -> AsyncIterator[Connector]:
    """Instantiate and open a connector for a DB row; always closes it."""
    if not row.is_active:
        raise ConfigurationError(f"Connector '{row.name}' is disabled")
    tenant = TenantContext(tenant_id=str(row.org_id), actor_id=actor_id, actor_type="system" if not actor_id else "user")
    policy = url_policy()
    auth_client = build_guarded_client(policy, timeout=15)
    secret = decrypt_credential(row.credential) if row.credential is not None else None
    ref = CredentialRef(credential_id=str(row.credential_id), tenant_id=str(row.org_id),
                        kind=row.credential.kind) if row.credential is not None else None
    cls = registry.get(row.connector_type)
    if secret is not None and secret.kind == "hmac_secret":
        auth = build_auth_provider(None, client=auth_client, policy=policy)
    else:
        auth = build_auth_provider(secret, client=auth_client, policy=policy, ref=ref, on_rotate=persist_rotated_secret)
    runtime = ConnectorRuntime(
        tenant=tenant, connector_id=str(row.id), auth=auth, url_policy=policy, object_store=object_store(),
        sqlite_root=sqlite_root(), metrics=PrometheusMetricsHook(), listeners=[collector] if collector else [],
    )
    conn = registry.create(cls.spec.type, row.config, runtime)
    try:
        await conn.open()
        yield conn
    finally:
        try:
            await conn.close()
        finally:
            await auth_client.aclose()


async def run_health_check(db: AsyncSession, row: m.Connector, actor_id: str | None = None) -> HealthReport:
    collector = OpEventCollector()
    try:
        async with open_connector(row, collector=collector, actor_id=actor_id) as conn:
            report = await conn.health_check()
    except Exception as exc:  # noqa: BLE001
        from integration_core import classify_exception
        from integration_core.connectors import HealthStatus

        err = classify_exception(exc)
        report = HealthReport(status=HealthStatus.UNHEALTHY, message=err.safe_message,
                              details={"category": err.category.value})
    row.health_status = report.status.value
    row.health_message = report.message[:500]
    row.health_latency_ms = report.latency_ms
    row.last_health_at = datetime.now(UTC)
    for ev in collector.drain(row.org_id, row.id, None):
        db.add(ev)
    db.add(m.OperationalEvent(org_id=row.org_id, connector_id=row.id, kind="health_check",
                              detail={"status": report.status.value, "latency_ms": report.latency_ms}))
    return report


def connector_role(connector_type: str) -> str:
    spec = registry.get(connector_type).spec
    return "source" if spec.kind == ConnectorKind.SOURCE else "target"
