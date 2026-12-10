"""Webhook ingestion endpoint (public, HMAC-authenticated) and webhook management."""

from __future__ import annotations

import json
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from integration_core.security import HmacSecret
from integration_core.webhooks import MAX_BODY_BYTES, sign_payload

from .. import models as m
from ..api_errors import APIError, bad_request
from ..audit import audit
from ..db import bind_org
from ..deps import DB, Perm, get_scoped
from ..ratelimit import enforce
from ..services import webhooks as wsvc
from ..services.credentials import decrypt_credential, rotate_credential
from .common import Pg, page_out, paginate, safe_payload, ser

router = APIRouter(tags=["webhooks"])


@router.post("/webhooks/{org_id}/{connector_id}", status_code=202)
async def receive(org_id: uuid.UUID, connector_id: uuid.UUID, request: Request, db: DB) -> dict[str, Any]:
    await enforce(f"webhook:{connector_id}", 600)
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise APIError(413, "payload_too_large", "Webhook body exceeds 1 MB")
    bind_org(db, org_id)
    return await wsvc.ingest(db, org_id, connector_id, body, {k.lower(): v for k, v in request.headers.items()})


def _endpoint(request: Request, org_id: uuid.UUID, connector_id: uuid.UUID) -> str:
    return str(request.base_url).rstrip("/") + f"/api/v1/webhooks/{org_id}/{connector_id}"


@router.get("/webhook-connectors")
async def webhook_connectors(request: Request, ctx: Perm("webhooks.read")) -> list[dict[str, Any]]:
    rows = (await ctx.db.execute(select(m.Connector).where(m.Connector.org_id == ctx.org_id,
                                                           m.Connector.connector_type == "webhook"))).scalars().all()
    out = []
    for c in rows:
        mp = (await ctx.db.execute(select(m.Mapping).where(m.Mapping.source_connector_id == c.id))).scalars().first()
        out.append({"id": str(c.id), "name": c.name, "is_active": c.is_active, "is_demo": c.is_demo,
                    "config": c.config, "endpoint": _endpoint(request, ctx.org_id, c.id),
                    "signature_header": "X-EIP-Signature", "signature_format": "t=<unix>,v1=<hex hmac-sha256>",
                    "secret_fingerprint": c.credential.fingerprint if c.credential else None,
                    "mapping": {"id": str(mp.id), "name": mp.name, "version": mp.current_version} if mp else None})
    return out


@router.get("/webhook-connectors/{connector_id}/events")
async def events(connector_id: uuid.UUID, ctx: Perm("webhooks.read"), p: Pg) -> dict:
    c = await get_scoped(ctx, m.Connector, connector_id, "Connector")
    rows, total = await paginate(ctx.db, select(m.InboundEvent).where(m.InboundEvent.connector_id == c.id)
                                 .order_by(m.InboundEvent.received_at.desc()), p)
    return page_out([ser(e, ["id", "event_id", "event_type", "occurred_at", "status", "job_id", "received_at"],
                         headers=e.headers, payload=safe_payload(e.payload)) for e in rows], total, p)


class TestEventIn(BaseModel):
    data: dict[str, Any] = Field(default_factory=lambda: {
        "id": "1001", "name": "Webhook Test Customer", "email": "webhook.test@example.com", "country": "us",
        "active": True})
    event_id: str | None = Field(default=None, max_length=200)
    occurred_at: datetime | None = None


@router.post("/webhook-connectors/{connector_id}/test-event")
async def send_test_event(connector_id: uuid.UUID, body: TestEventIn, ctx: Perm("webhooks.test")) -> dict[str, Any]:
    """Signs a sample event with the stored secret and submits it through the real ingestion path."""
    c = await get_scoped(ctx, m.Connector, connector_id, "Connector")
    if c.connector_type != "webhook" or c.credential is None:
        raise bad_request("Connector is not a configured webhook source")
    secret = decrypt_credential(c.credential)
    if not isinstance(secret, HmacSecret):
        raise bad_request("Webhook credential must be an HMAC secret")
    occurred = body.occurred_at or datetime.now(timezone.utc)
    data = {**body.data, "updated_at": body.data.get("updated_at", occurred.isoformat())}
    event = {"event_id": body.event_id or f"test-{secrets.token_hex(6)}", "event_type": "record.upserted",
             "entity": c.config.get("entity", "records"), "occurred_at": occurred.isoformat(), "data": data}
    raw = json.dumps(event).encode()
    headers = {wsvc.SIGNATURE_HEADER: sign_payload(secret.secret.get_secret_value(), raw),
               "content-type": "application/json", "user-agent": "eip-test-sender"}
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="webhook.test_sent", resource_type="connector", resource_id=c.id,
                details={"event_id": event["event_id"]})
    await ctx.db.commit()
    return await wsvc.ingest(ctx.db, ctx.org_id, c.id, raw, headers)


@router.post("/webhook-connectors/{connector_id}/rotate-secret")
async def rotate_secret(connector_id: uuid.UUID, ctx: Perm("webhooks.write")) -> dict[str, Any]:
    """Generates a new signing secret. It is returned ONCE so it can be given to the sender."""
    c = await get_scoped(ctx, m.Connector, connector_id, "Connector")
    if c.connector_type != "webhook" or c.credential is None:
        raise bad_request("Connector is not a configured webhook source")
    new = "whsec_" + secrets.token_urlsafe(24)
    await rotate_credential(ctx.db, c.credential, {"secret": new})
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="webhook.secret_rotated", resource_type="connector", resource_id=c.id)
    await ctx.db.commit()
    return {"secret": new, "note": "Store this secret now; it will not be shown again."}
