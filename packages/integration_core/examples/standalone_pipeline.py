"""Standalone use of integration-core with NO web framework and NO database.

Shows how a consuming application (e.g. Project 2) wires its own connector, mapping,
validation, idempotency and record-state stores into the shared record pipeline.

Run:  python packages/integration_core/examples/standalone_pipeline.py
"""

from __future__ import annotations

import asyncio
from typing import Any

from integration_core import (
    Capability,
    ConnectorKind,
    ConnectorRegistry,
    ConnectorRuntime,
    ConnectorSpec,
    EntitySchema,
    FieldMapping,
    FieldSpec,
    MappingSpec,
    PipelineConfig,
    RawRecord,
    RecordProcessor,
    RecordState,
    RetryPolicy,
    Rule,
    TargetConnector,
    TargetRecord,
    TenantContext,
    TransformStep,
    TransientError,
    WriteResult,
)
from integration_core.sync import InMemoryIdempotencyStore
from pydantic import BaseModel


# ---------------------------------------------------------------- 1. a custom target connector
class MemoryTargetConfig(BaseModel):
    fail_first_write: bool = False


class MemoryTarget(TargetConnector):
    """A toy target that stores records in a dict. Real connectors call an external API."""

    spec = ConnectorSpec(type="memory_target", display_name="In-memory target", kind=ConnectorKind.TARGET,
                         config_model=MemoryTargetConfig,
                         capabilities=frozenset({Capability.WRITE, Capability.UPSERT, Capability.LOOKUP}))

    def __init__(self, config: Any, runtime: ConnectorRuntime) -> None:
        super().__init__(config, runtime)
        self.rows: dict[str, dict[str, Any]] = {}
        self._failed_once = False

    async def get(self, entity: str, key: str) -> TargetRecord | None:
        data = self.rows.get(key)
        return TargetRecord(key=key, data=data) if data is not None else None

    async def upsert(self, entity: str, key: str, payload: dict[str, Any], *,
                     idempotency_key: str | None = None) -> WriteResult:
        if self.config.fail_first_write and not self._failed_once:
            self._failed_once = True
            raise TransientError("simulated 503 from target")      # retried with backoff
        op = "updated" if key in self.rows else "created"
        if self.rows.get(key) == payload:
            op = "unchanged"
        self.rows[key] = dict(payload)
        return WriteResult(key=key, operation=op)


# ---------------------------------------------------------------- 2. app-owned state store
class MemoryStateStore:
    """Implements the RecordStateStore protocol; the platform app uses PostgreSQL instead."""

    def __init__(self) -> None:
        self.states: dict[str, RecordState] = {}

    async def get(self, external_id: str) -> RecordState | None:
        return self.states.get(external_id)


async def main() -> None:
    registry = ConnectorRegistry()
    registry.register(MemoryTarget)
    runtime = ConnectorRuntime(tenant=TenantContext(tenant_id="tenant-a", actor_id="example"))
    target = registry.create("memory_target", {"fail_first_write": True}, runtime)

    # ------------------------------------------------------------ 3. mapping + canonical schema
    mapping = MappingSpec(
        source_entity="vendors", target_entity="vendors", key_field="vendor_id", id_source="VendorNo",
        fields=[
            FieldMapping(target="vendor_id", source="VendorNo", type="string", required=True,
                         transforms=[TransformStep(op="trim")]),
            FieldMapping(target="name", source="VendorName", type="string", required=True,
                         transforms=[TransformStep(op="collapse_whitespace"), TransformStep(op="title_case")]),
            FieldMapping(target="email", source="Email", type="string",
                         transforms=[TransformStep(op="trim"), TransformStep(op="lowercase"),
                                     TransformStep(op="null_if_empty")]),
            FieldMapping(target="country", source="Country", type="string",
                         transforms=[TransformStep(op="uppercase")]),
        ])
    schema = EntitySchema(entity_type="vendor", key_field="vendor_id", fields=[
        FieldSpec(name="vendor_id", required=True, rules=[Rule(kind="not_blank")]),
        FieldSpec(name="name", required=True, rules=[Rule(kind="min_length", value=2)]),
        FieldSpec(name="email", rules=[Rule(kind="email")]),
        FieldSpec(name="country", rules=[Rule(kind="country_code")]),
    ])

    state = MemoryStateStore()
    processor = RecordProcessor(
        PipelineConfig(tenant_id="tenant-a", source_connector_id="erp-1", source_system="legacy_erp",
                       target_connector_id="mem-1", target_entity="vendors", mapping=mapping, entity_schema=schema,
                       retry=RetryPolicy(max_attempts=3, base_delay=0.01)),
        target=target, idempotency=InMemoryIdempotencyStore(), state=state)

    rows = [
        {"VendorNo": " V-1 ", "VendorName": "acme   supplies", "Email": " AP@Acme.example ", "Country": "us"},
        {"VendorNo": "V-2", "VendorName": "Globex", "Email": "not-an-email", "Country": "de"},
        {"VendorNo": "V-1", "VendorName": "acme supplies", "Email": "ap@acme.example", "Country": "US"},
    ]
    async with target:
        for i, row in enumerate(rows):
            out = await processor.process(RawRecord(external_id=row["VendorNo"].strip(), data=row,
                                                    source_ref=f"row {i + 1}"))
            print(f"{out.source_ref}: {out.status:<12} attempts={out.attempts}",
                  [f"{x.path}: {x.message}" for x in out.issues] or "")
            if out.succeeded and out.written_payload is not None:
                # The app persists the new baseline (the platform does this transactionally per batch).
                state.states[out.external_id] = RecordState(target_key=out.target_key or "",
                                                            content_hash=out.content_hash or "",
                                                            baseline=out.written_payload)
    print("target now holds:", target.rows)


if __name__ == "__main__":
    asyncio.run(main())
