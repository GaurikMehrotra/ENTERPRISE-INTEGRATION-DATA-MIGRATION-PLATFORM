"""Audit events, connector lifecycle events, structured logging and metrics hooks."""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from ..context import get_correlation_id, get_tenant_context
from ..security.redaction import RedactingFilter, redact


# ---------------------------------------------------------------- audit
class AuditEvent(BaseModel):
    """Append-only audit fact. ``details`` is redacted before it reaches any sink."""

    tenant_id: str | None
    actor_id: str | None
    actor_type: str = "user"
    action: str                      # e.g. "connector.created", "dlq.replayed"
    resource_type: str
    resource_id: str | None = None
    correlation_id: str | None = None
    outcome: str = "success"         # success | denied | failure
    details: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def model_post_init(self, __context: Any) -> None:
        self.details = redact(self.details)
        if self.correlation_id is None:
            self.correlation_id = get_correlation_id()


@runtime_checkable
class AuditSink(Protocol):
    async def emit(self, event: AuditEvent) -> None: ...


class InMemoryAuditSink:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    async def emit(self, event: AuditEvent) -> None:
        self.events.append(event)


# ---------------------------------------------------------------- lifecycle events
class LifecycleEventType(StrEnum):
    OPENED = "connector.opened"
    CLOSED = "connector.closed"
    HEALTH_CHECKED = "connector.health_checked"
    RATE_LIMITED = "connector.rate_limited"
    RETRY = "connector.retry"
    AUTH_REFRESHED = "connector.auth_refreshed"
    ERROR = "connector.error"


class LifecycleEvent(BaseModel):
    type: LifecycleEventType
    connector_type: str
    connector_id: str | None = None
    tenant_id: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class EventListener(Protocol):
    async def __call__(self, event: LifecycleEvent) -> None: ...


# ---------------------------------------------------------------- metrics
@runtime_checkable
class MetricsHook(Protocol):
    def increment(self, name: str, value: float = 1.0, **labels: str) -> None: ...

    def observe(self, name: str, value: float, **labels: str) -> None: ...


class NoopMetrics:
    def increment(self, name: str, value: float = 1.0, **labels: str) -> None:
        return None

    def observe(self, name: str, value: float, **labels: str) -> None:
        return None


class InMemoryMetrics:
    def __init__(self) -> None:
        self.counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self.observations: list[tuple[str, float, dict[str, str]]] = []

    def increment(self, name: str, value: float = 1.0, **labels: str) -> None:
        k = (name, tuple(sorted(labels.items())))
        self.counters[k] = self.counters.get(k, 0) + value

    def observe(self, name: str, value: float, **labels: str) -> None:
        self.observations.append((name, value, labels))


# ---------------------------------------------------------------- structured logging
class JsonFormatter(logging.Formatter):
    """One JSON object per line with correlation id and tenant automatically attached."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "correlation_id": get_correlation_id(),
        }
        t = get_tenant_context()
        if t:
            payload["tenant_id"] = t.tenant_id
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(redact(fields))
        if record.exc_info:
            payload["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
        return json.dumps(payload, default=str)


def configure_json_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactingFilter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def log_event(logger: logging.Logger, msg: str, level: int = logging.INFO, **fields: Any) -> None:
    logger.log(level, msg, extra={"fields": fields})


__all__ = [
    "AuditEvent", "AuditSink", "EventListener", "InMemoryAuditSink", "InMemoryMetrics", "JsonFormatter",
    "LifecycleEvent", "LifecycleEventType", "MetricsHook", "NoopMetrics", "configure_json_logging",
    "get_logger", "log_event",
]
