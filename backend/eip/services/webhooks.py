"""Webhook ingestion: verify, persist (dedupe), enqueue; events feed the normal sync pipeline."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from integration_core.errors import MalformedRecordError, SecurityViolation
from integration_core.security import HmacSecret, redact
from integration_core.webhooks import parse_event, verify_signature

from .. import models as m
from ..api_errors import APIError
from ..audit import audit
from ..db import org_session
from ..metrics import WEBHOOKS
from .credentials import decrypt_credential
from .jobs import create_job
from .queue import enqueue

SIGNATURE_HEADER = "x-eip-signature"


async def ingest(db: AsyncSession, org_id: uuid.UUID, connector_id: uuid.UUID, body: bytes,
                 headers: dict[str, str]) -> dict[str, Any]:
    conn = (await db.execute(select(m.Connector).where(m.Connector.id == connector_id, m.Connector.org_id == org_id))
            ).scalar_one_or_none()
    # Unknown connector and bad signature produce the same 401 to avoid endpoint enumeration.
    if conn is None or conn.connector_type != "webhook" or not conn.is_active or conn.credential is None:
        WEBHOOKS.labels("rejected").inc()
        raise APIError(401, "invalid_signature", "Signature verification failed")
    secret = decrypt_credential(conn.credential)
    if not isinstance(secret, HmacSecret):
        raise APIError(401, "invalid_signature", "Signature verification failed")
    try:
        verify_signature(secret.secret.get_secret_value(), body, headers.get(SIGNATURE_HEADER),
                         tolerance_seconds=int(conn.config.get("tolerance_seconds", 300)))
    except SecurityViolation as exc:
        WEBHOOKS.labels("rejected").inc()
        await audit(db, org_id=org_id, actor_id=None, actor_type="webhook", action="webhook.rejected",
                    resource_type="connector", resource_id=conn.id, outcome="denied",
                    details={"reason": exc.safe_message})
        await db.commit()
        raise APIError(401, "invalid_signature", "Signature verification failed") from None
    try:
        event = parse_event(body)
    except MalformedRecordError as exc:
        WEBHOOKS.labels("malformed").inc()
        raise APIError(422, "invalid_event", exc.safe_message) from None
    if event.entity != conn.config.get("entity", event.entity):
        raise APIError(422, "invalid_event", f"Connector accepts entity '{conn.config.get('entity')}' only")
    safe_headers = redact({k: v for k, v in headers.items() if k.lower() in
                           {"content-type", "user-agent", SIGNATURE_HEADER, "x-request-id"}})
    res = await db.execute(insert(m.InboundEvent).values(
        org_id=org_id, connector_id=conn.id, event_id=event.event_id, event_type=event.event_type,
        occurred_at=event.occurred_at, payload=event.model_dump(mode="json"), headers=safe_headers,
        status="received").on_conflict_do_nothing(index_elements=["connector_id", "event_id"]).returning(m.InboundEvent.id))
    row = res.first()
    if row is None:
        WEBHOOKS.labels("duplicate").inc()
        await db.commit()
        return {"status": "duplicate", "event_id": event.event_id}
    await enqueue(db, org_id, "process_webhooks", {"connector_id": str(conn.id)},
                  dedupe_key=f"webhooks:{conn.id}", delay_seconds=1)
    await db.commit()
    WEBHOOKS.labels("accepted").inc()
    return {"status": "accepted", "event_id": event.event_id, "id": str(row[0])}


async def process_pending(task: dict[str, Any]) -> None:
    """Turn all pending events of a webhook connector into one sync job (same pipeline)."""
    org_id = task["org_id"]
    connector_id = uuid.UUID(task["payload"]["connector_id"])
    async with org_session(org_id) as db:
        mapping = (await db.execute(select(m.Mapping).where(m.Mapping.source_connector_id == connector_id,
                                                            m.Mapping.is_active.is_(True),
                                                            m.Mapping.current_version > 0)
                                    .order_by(m.Mapping.created_at).limit(1))).scalar_one_or_none()
        events = (await db.execute(select(m.InboundEvent).where(m.InboundEvent.connector_id == connector_id,
                                                                m.InboundEvent.status == "received")
                                   .order_by(m.InboundEvent.received_at).limit(1000).with_for_update(skip_locked=True))
                  ).scalars().all()
        if not events:
            return
        if mapping is None:
            for e in events:
                e.status = "failed"
            await db.commit()
            return
        job = await create_job(db, org_id=org_id, mapping=mapping, user_id=None, trigger="webhook",
                               params={"inbound_event_ids": [str(e.id) for e in events]},
                               actor_type="webhook", actor_label="webhook")
        await db.execute(update(m.InboundEvent).where(m.InboundEvent.id.in_([e.id for e in events]))
                         .values(status="processing", job_id=job.id))
        await db.commit()
