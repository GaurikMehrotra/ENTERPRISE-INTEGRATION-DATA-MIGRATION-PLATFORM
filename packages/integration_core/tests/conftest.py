"""Shared fixtures for integration-core unit tests (no network, no database)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from integration_core import (
    Capability,
    ConnectorKind,
    ConnectorRuntime,
    ConnectorSpec,
    RecordState,
    TargetConnector,
    TargetRecord,
    TenantContext,
    TransientError,
    WriteResult,
)
from pydantic import BaseModel


def run(coro):
    return asyncio.run(coro)


class NoConfig(BaseModel):
    pass


class MemoryTarget(TargetConnector):
    """Deterministic in-memory target with scriptable failures."""

    spec = ConnectorSpec(type="test_memory_target", display_name="Memory target", kind=ConnectorKind.TARGET,
                         config_model=NoConfig,
                         capabilities=frozenset({Capability.WRITE, Capability.LOOKUP, Capability.LIST}))

    def __init__(self, config: Any = None, runtime: ConnectorRuntime | None = None) -> None:
        super().__init__(config or {}, runtime or ConnectorRuntime(tenant=TenantContext(tenant_id="t1")))
        self.rows: dict[str, dict[str, Any]] = {}
        self.fail_next: list[Exception] = []
        self.writes = 0

    async def get(self, entity: str, key: str) -> TargetRecord | None:
        return TargetRecord(key=key, data=dict(self.rows[key])) if key in self.rows else None

    async def upsert(self, entity: str, key: str, payload: dict[str, Any], *,
                     idempotency_key: str | None = None) -> WriteResult:
        if self.fail_next:
            raise self.fail_next.pop(0)
        self.writes += 1
        op = "updated" if key in self.rows else "created"
        self.rows[key] = dict(payload)
        return WriteResult(key=key, operation=op)

    async def list_records(self, entity: str, limit: int = 1000) -> list[TargetRecord]:
        return [TargetRecord(key=k, data=v) for k, v in list(self.rows.items())[:limit]]


class MemoryStates:
    def __init__(self) -> None:
        self.data: dict[str, RecordState] = {}

    async def get(self, external_id: str) -> RecordState | None:
        return self.data.get(external_id)

    def save(self, outcome, updated_at=None) -> None:
        if outcome.succeeded and outcome.written_payload is not None:
            self.data[outcome.external_id] = RecordState(target_key=outcome.target_key, content_hash=outcome.content_hash,
                                                         baseline=outcome.written_payload,
                                                         source_updated_at=updated_at)


@pytest.fixture
def target() -> MemoryTarget:
    return MemoryTarget()


@pytest.fixture
def states() -> MemoryStates:
    return MemoryStates()


__all__ = ["MemoryStates", "MemoryTarget", "TransientError", "run"]
