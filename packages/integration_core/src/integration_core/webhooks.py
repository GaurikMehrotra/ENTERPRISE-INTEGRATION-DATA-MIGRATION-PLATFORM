"""Webhook ingestion primitives: HMAC signatures, timestamp tolerance, replay protection,
event parsing. Framework-independent: callers pass raw body bytes and headers.

Signature header format (Stripe-style)::

    X-Signature: t=<unix seconds>,v1=<hex hmac_sha256(secret, f"{t}.{body}")>
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field, ValidationError

from .errors import MalformedRecordError, SecurityViolation

DEFAULT_TOLERANCE_SECONDS = 300
MAX_BODY_BYTES = 1024 * 1024


def sign_payload(secret: str, body: bytes, timestamp: int | None = None) -> str:
    ts = int(time.time()) if timestamp is None else timestamp
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={ts},v1={mac}"


def verify_signature(secret: str, body: bytes, header: str | None, *,
                     tolerance_seconds: int = DEFAULT_TOLERANCE_SECONDS, now: float | None = None) -> int:
    """Verify and return the signed timestamp. Raises SecurityViolation on any failure."""
    if not header:
        raise SecurityViolation("Missing signature header")
    parts: dict[str, list[str]] = {}
    for item in header.split(","):
        if "=" in item:
            k, v = item.strip().split("=", 1)
            parts.setdefault(k, []).append(v)
    try:
        ts = int(parts["t"][0])
    except (KeyError, ValueError, IndexError):
        raise SecurityViolation("Malformed signature header") from None
    current = time.time() if now is None else now
    if abs(current - ts) > tolerance_seconds:
        raise SecurityViolation("Signature timestamp outside tolerance window")
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, sig) for sig in parts.get("v1", [])):
        raise SecurityViolation("Invalid signature")
    return ts


class WebhookEvent(BaseModel):
    """Generic event envelope accepted by the platform's webhook endpoints."""

    event_id: str = Field(min_length=1, max_length=200)
    event_type: str = Field(default="record.upserted", max_length=100)
    entity: str = Field(min_length=1, max_length=64)
    occurred_at: datetime
    data: dict[str, Any] | list[dict[str, Any]]

    def records(self) -> list[dict[str, Any]]:
        return self.data if isinstance(self.data, list) else [self.data]


def parse_event(body: bytes) -> WebhookEvent:
    if len(body) > MAX_BODY_BYTES:
        raise MalformedRecordError("Webhook body too large")
    try:
        ev = WebhookEvent.model_validate(json.loads(body))
    except (ValueError, ValidationError):
        raise MalformedRecordError("Webhook body is not a valid event envelope") from None
    if ev.occurred_at.tzinfo is None:
        ev.occurred_at = ev.occurred_at.replace(tzinfo=timezone.utc)
    return ev


@runtime_checkable
class ReplayGuard(Protocol):
    """Durable 'seen event' store. ``remember`` returns False if the event was seen before."""

    async def remember(self, scope: str, event_id: str) -> bool: ...


class InMemoryReplayGuard:
    def __init__(self) -> None:
        self._seen: set[tuple[str, str]] = set()

    async def remember(self, scope: str, event_id: str) -> bool:
        k = (scope, event_id)
        if k in self._seen:
            return False
        self._seen.add(k)
        return True

__all__ = [
    "DEFAULT_TOLERANCE_SECONDS",
    "MAX_BODY_BYTES",
    "sign_payload",
    "verify_signature",
    "WebhookEvent",
    "parse_event",
    "ReplayGuard",
    "InMemoryReplayGuard",
]
