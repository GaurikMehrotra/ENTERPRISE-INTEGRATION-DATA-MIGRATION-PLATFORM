"""Tenant and correlation context propagated through async call chains."""

from __future__ import annotations

import contextvars
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from pydantic import BaseModel, ConfigDict, Field


class TenantContext(BaseModel):
    """Identifies who an operation runs for. Immutable and safe to log."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str
    actor_id: str | None = None
    actor_type: str = "user"  # user | system | webhook
    correlation_id: str = Field(default_factory=lambda: uuid.uuid4().hex)


_correlation_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("ic_correlation_id", default=None)
_tenant: contextvars.ContextVar[TenantContext | None] = contextvars.ContextVar("ic_tenant", default=None)


def new_correlation_id() -> str:
    return uuid.uuid4().hex


def get_correlation_id() -> str | None:
    return _correlation_id.get()


def set_correlation_id(value: str | None) -> contextvars.Token:
    return _correlation_id.set(value)


def get_tenant_context() -> TenantContext | None:
    return _tenant.get()


@contextmanager
def tenant_scope(ctx: TenantContext) -> Iterator[TenantContext]:
    """Bind tenant + correlation id for the duration of a block (async-safe via contextvars)."""
    t1 = _tenant.set(ctx)
    t2 = _correlation_id.set(ctx.correlation_id)
    try:
        yield ctx
    finally:
        _tenant.reset(t1)
        _correlation_id.reset(t2)

__all__ = [
    "TenantContext",
    "get_correlation_id",
    "get_tenant_context",
    "new_correlation_id",
    "set_correlation_id",
    "tenant_scope",
]
