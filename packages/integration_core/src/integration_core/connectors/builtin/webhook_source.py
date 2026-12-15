"""Webhook (push) source: events arrive over HTTP and are turned into RawRecords that
flow through the same mapping/validation/sync pipeline as pulled records."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from ...errors import ConfigurationError
from ...paths import MISSING, get_path
from ...sync.primitives import Cursor
from ...webhooks import WebhookEvent
from ..base import (
    AuthType,
    Capability,
    ConnectorKind,
    ConnectorSpec,
    EntityDescriptor,
    RawRecord,
    SourceConnector,
    SourcePage,
)
from ..registry import register_connector


class WebhookSourceConfig(BaseModel):
    entity: str = Field(default="records", pattern=r"^[a-z][a-z0-9_]{0,48}$")
    id_field: str = "id"
    updated_at_field: str | None = "updated_at"
    tolerance_seconds: int = Field(default=300, ge=30, le=3600)


def _ts(v: object) -> datetime | None:
    if v in (None, "", MISSING):
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


@register_connector
class WebhookSourceConnector(SourceConnector):
    spec = ConnectorSpec(
        type="webhook", display_name="Inbound Webhook", kind=ConnectorKind.SOURCE, config_model=WebhookSourceConfig,
        capabilities=frozenset({Capability.WEBHOOKS}), auth_types=frozenset({AuthType.HMAC}),
        description="Receives signed JSON events pushed by external systems.",
    )
    config: WebhookSourceConfig

    async def list_entities(self) -> list[EntityDescriptor]:
        return [EntityDescriptor(name=self.config.entity, description="Pushed via webhook")]

    async def fetch(self, entity: str, cursor: Cursor | None, batch_size: int) -> AsyncIterator[SourcePage]:
        raise ConfigurationError("Webhook sources are push-only; events are processed as they arrive")
        yield  # pragma: no cover

    def records_from_event(self, event: WebhookEvent) -> list[RawRecord]:
        out = []
        for i, item in enumerate(event.records()):
            rid = get_path(item, self.config.id_field)
            upd = get_path(item, self.config.updated_at_field) if self.config.updated_at_field else None
            ok = rid not in (MISSING, None, "")
            out.append(RawRecord(
                external_id=str(rid) if ok else f"{event.event_id}-{i}", data=item,
                updated_at=_ts(upd) or event.occurred_at,
                event_id=event.event_id if len(event.records()) == 1 else f"{event.event_id}:{i}",
                source_ref=f"webhook event {event.event_id}#{i}",
                parse_error=None if ok else f"Missing id field '{self.config.id_field}'",
            ))
        return out
