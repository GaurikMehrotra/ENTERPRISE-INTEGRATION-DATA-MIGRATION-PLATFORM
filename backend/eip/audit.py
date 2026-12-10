"""Audit sink writing integration_core AuditEvents to the append-only audit table."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from integration_core import get_correlation_id
from integration_core.observability import AuditEvent as CoreAuditEvent

from . import models as m


def _uuid(v: str | uuid.UUID | None) -> uuid.UUID | None:
    if v is None:
        return None
    return v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))


async def audit(db: AsyncSession, *, org_id: uuid.UUID | str | None, actor_id: uuid.UUID | str | None,
                action: str, resource_type: str, resource_id: Any = None, outcome: str = "success",
                actor_type: str = "user", actor_label: str = "", ip: str | None = None,
                details: dict[str, Any] | None = None) -> None:
    """Add an audit row to the current transaction (committed atomically with the change)."""
    ev = CoreAuditEvent(tenant_id=str(org_id) if org_id else None, actor_id=str(actor_id) if actor_id else None,
                        actor_type=actor_type, action=action, resource_type=resource_type,
                        resource_id=str(resource_id) if resource_id is not None else None, outcome=outcome,
                        details=details or {})
    db.add(m.AuditEvent(
        org_id=_uuid(ev.tenant_id), actor_id=_uuid(ev.actor_id), actor_type=ev.actor_type, actor_label=actor_label[:320],
        action=ev.action, resource_type=ev.resource_type, resource_id=ev.resource_id, outcome=ev.outcome,
        correlation_id=ev.correlation_id or get_correlation_id(), ip_address=ip, details=ev.details,
    ))


class DbAuditSink:
    """integration_core.observability.AuditSink implementation (for core-emitted events)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def emit(self, event: CoreAuditEvent) -> None:
        await audit(self.db, org_id=event.tenant_id, actor_id=event.actor_id, actor_type=event.actor_type,
                    action=event.action, resource_type=event.resource_type, resource_id=event.resource_id,
                    outcome=event.outcome, details=event.details)
