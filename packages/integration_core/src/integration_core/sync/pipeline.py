"""The reusable per-record synchronization pipeline.

raw record ─► malformed? ─► map ─► validate ─► canonical envelope ─► stale/unchanged? ─►
idempotency claim ─► target lookup ─► conflict policy ─► upsert (bounded retries) ─► outcome

The pipeline is storage-agnostic. Applications provide a :class:`RecordStateStore`
(last-synced baseline per record) and an :class:`IdempotencyStore`, and persist the
returned :class:`RecordOutcome` however they like (Project 1 uses PostgreSQL).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from ..canonical import CanonicalRecord, EntitySchema, ExternalId, Provenance, content_hash
from ..connectors.base import RawRecord, TargetConnector, TargetRecord, WriteResult
from ..errors import ErrorCategory, IntegrationError, SyncError
from ..mapping.engine import FieldTrace, MappingEngine
from ..mapping.models import MappingSpec
from ..observability import MetricsHook, NoopMetrics
from ..paths import MISSING, get_path
from ..validation.base import ValidationIssue
from .conflicts import ConflictDecision, ConflictPolicy, resolve_conflicts
from .primitives import IdempotencyStore, make_idempotency_key
from .retry import AttemptRecord, RetryCallback, RetryPolicy, retry_async

OutcomeStatus = Literal["created", "updated", "unchanged", "duplicate", "stale", "quarantined", "dead_lettered",
                        "conflict"]


class RecordState(BaseModel):
    """What we know about a record from previous successful syncs."""

    target_key: str
    content_hash: str
    baseline: dict[str, Any]
    source_updated_at: datetime | None = None


@runtime_checkable
class RecordStateStore(Protocol):
    async def get(self, external_id: str) -> RecordState | None: ...


class RecordOutcome(BaseModel):
    status: OutcomeStatus
    external_id: str
    source_ref: str
    canonical: CanonicalRecord | None = None
    mapped: dict[str, Any] | None = None
    traces: list[FieldTrace] = Field(default_factory=list)
    issues: list[ValidationIssue] = Field(default_factory=list)
    error: SyncError | None = None
    attempts: int = 0
    idempotency_key: str | None = None
    target_key: str | None = None
    write: WriteResult | None = None
    written_payload: dict[str, Any] | None = None   # new baseline to persist on success
    content_hash: str | None = None
    conflict: ConflictDecision | None = None
    target_snapshot: dict[str, Any] | None = None

    @property
    def succeeded(self) -> bool:
        return self.status in ("created", "updated", "unchanged", "duplicate", "stale")


class PipelineConfig(BaseModel):
    model_config = {"arbitrary_types_allowed": True}

    tenant_id: str
    source_connector_id: str
    source_system: str
    target_connector_id: str
    target_entity: str
    mapping: MappingSpec
    entity_schema: EntitySchema | None = None
    conflict_policy: ConflictPolicy = ConflictPolicy.MANUAL
    field_policies: dict[str, ConflictPolicy] = Field(default_factory=dict)
    retry: RetryPolicy = Field(default_factory=RetryPolicy)
    write_timeout_seconds: float = 30.0


class RecordProcessor:
    def __init__(self, cfg: PipelineConfig, *, target: TargetConnector, idempotency: IdempotencyStore,
                 state: RecordStateStore, engine: MappingEngine | None = None,
                 metrics: MetricsHook | None = None, on_retry: RetryCallback | None = None) -> None:
        self.cfg = cfg
        self.target = target
        self.idem = idempotency
        self.state = state
        self.engine = engine or MappingEngine()
        self.metrics = metrics or NoopMetrics()
        self.on_retry = on_retry
        self._overlay: dict[str, RecordState] = {}   # states written during this run

    def map_and_validate(self, raw: RawRecord) -> RecordOutcome | tuple[CanonicalRecord, list[FieldTrace]]:
        """Pure stage used by both execution and previews."""
        cfg = self.cfg
        if raw.parse_error:
            return RecordOutcome(status="quarantined", external_id=raw.external_id, source_ref=raw.source_ref,
                                 issues=[ValidationIssue(path="", code="malformed", message=raw.parse_error,
                                                         category=ErrorCategory.MALFORMED, validator="source")],
                                 error=SyncError(category=ErrorCategory.MALFORMED, message=raw.parse_error))
        mres = self.engine.apply(cfg.mapping, raw.data)
        issues = list(mres.issues)
        payload = mres.output
        validators = ["mapping"]
        if not issues and cfg.entity_schema is not None:
            vres = cfg.entity_schema.validate_payload(payload)
            issues.extend(vres.issues)
            validators += vres.validators
            if vres.valid and vres.normalized is not None:
                payload = vres.normalized
        if issues:
            first = issues[0]
            return RecordOutcome(
                status="quarantined", external_id=raw.external_id, source_ref=raw.source_ref, mapped=payload,
                traces=mres.traces, issues=issues,
                error=SyncError(category=first.category, message=first.message, path=first.path, code=first.code),
            )
        key = get_path(payload, cfg.mapping.key_field)
        if key is MISSING or key in (None, ""):
            msg = f"Key field '{cfg.mapping.key_field}' is empty"
            return RecordOutcome(status="quarantined", external_id=raw.external_id, source_ref=raw.source_ref,
                                 mapped=payload, traces=mres.traces,
                                 issues=[ValidationIssue(path=cfg.mapping.key_field, code="required", message=msg)],
                                 error=SyncError(category=ErrorCategory.VALIDATION, message=msg,
                                                 path=cfg.mapping.key_field))
        canonical = CanonicalRecord(
            tenant_id=cfg.tenant_id, entity_type=cfg.mapping.target_entity,
            schema_version=cfg.entity_schema.version if cfg.entity_schema else 1,
            external_id=ExternalId(system=cfg.source_system, id=raw.external_id, namespace=cfg.mapping.source_entity),
            provenance=Provenance(connector_type=cfg.source_system, connector_id=cfg.source_connector_id,
                                  source_ref=raw.source_ref, event_id=raw.event_id),
            payload=payload, source_updated_at=raw.updated_at,
            metadata={"mapping_fingerprint": mres.mapping_fingerprint, "validators": validators},
        )
        return canonical, mres.traces

    async def _state(self, external_id: str) -> RecordState | None:
        if external_id in self._overlay:
            return self._overlay[external_id]
        return await self.state.get(external_id)

    async def process(self, raw: RawRecord, *, force_write: bool = False) -> RecordOutcome:
        cfg = self.cfg
        staged = self.map_and_validate(raw)
        if isinstance(staged, RecordOutcome):
            self.metrics.increment("records_processed_total", status=staged.status)
            return staged
        canonical, traces = staged
        payload = canonical.payload
        chash = content_hash(payload)
        key = str(get_path(payload, cfg.mapping.key_field))
        base = dict(external_id=raw.external_id, source_ref=raw.source_ref, canonical=canonical, mapped=payload,
                    traces=traces, content_hash=chash, target_key=key)

        prev = await self._state(raw.external_id)
        if prev and raw.updated_at and prev.source_updated_at and raw.updated_at < prev.source_updated_at:
            return self._done(RecordOutcome(status="stale", **base))
        if prev and prev.content_hash == chash and not force_write:
            return self._done(RecordOutcome(status="unchanged", **base))

        idem_key = make_idempotency_key(tenant_id=cfg.tenant_id, connector_id=cfg.target_connector_id,
                                        entity=cfg.target_entity, external_id=raw.external_id,
                                        discriminator=raw.event_id or chash)
        base["idempotency_key"] = idem_key
        if not await self.idem.claim(idem_key):
            return self._done(RecordOutcome(status="duplicate", **base))

        attempts_total = 0

        async def counting_retry(rec: AttemptRecord) -> None:
            if self.on_retry:
                await self.on_retry(rec)

        try:
            # ``attempts`` reports write attempts; lookup retries are still surfaced via on_retry.
            existing, _ = await retry_async(lambda: self.target.get(cfg.target_entity, key), cfg.retry,
                                            timeout=cfg.write_timeout_seconds, on_retry=counting_retry)
            decision = self._decide(payload, existing, prev, raw)
            if decision.action == "manual":
                await self.idem.release(idem_key)
                return self._done(RecordOutcome(
                    status="conflict", conflict=decision, attempts=attempts_total,
                    target_snapshot=existing.data if existing else None,
                    error=SyncError(category=ErrorCategory.CONFLICT, message=decision.reason), **base))
            if decision.action == "skip":
                await self.idem.complete(idem_key, {"result": "target_retained"})
                self._overlay[raw.external_id] = RecordState(target_key=key, content_hash=chash,
                                                             baseline=decision.payload,
                                                             source_updated_at=raw.updated_at)
                return self._done(RecordOutcome(status="unchanged", conflict=decision, attempts=attempts_total,
                                                written_payload=decision.payload, **base))
            write, n = await retry_async(
                lambda: self.target.upsert(cfg.target_entity, key, decision.payload, idempotency_key=idem_key),
                cfg.retry, timeout=cfg.write_timeout_seconds, on_retry=counting_retry)
            attempts_total += n
        except IntegrationError as err:
            await self.idem.release(idem_key)
            return self._done(RecordOutcome(status="dead_lettered", error=err.to_sync_error(),
                                            attempts=attempts_total + int(err.details.get("attempts", 1)), **base))
        await self.idem.complete(idem_key, write.model_dump())
        self._overlay[raw.external_id] = RecordState(target_key=key, content_hash=chash, baseline=decision.payload,
                                                     source_updated_at=raw.updated_at)
        status: OutcomeStatus = "created" if write.operation == "created" else (
            "unchanged" if write.operation == "unchanged" else "updated")
        if write.replayed:
            status = "duplicate"
        return self._done(RecordOutcome(status=status, write=write, written_payload=decision.payload,
                                        conflict=decision if decision.conflicts else None,
                                        attempts=attempts_total, **base))

    def _decide(self, payload: dict[str, Any], existing: TargetRecord | None, prev: RecordState | None,
                raw: RawRecord) -> ConflictDecision:
        fields = [f.target for f in self.cfg.mapping.fields]
        return resolve_conflicts(
            source=payload, target=existing.data if existing else None, fields=fields,
            baseline=prev.baseline if prev else None, policy=self.cfg.conflict_policy,
            field_policies=self.cfg.field_policies, source_updated_at=raw.updated_at,
            target_updated_at=existing.updated_at if existing else None,
        )

    def _done(self, outcome: RecordOutcome) -> RecordOutcome:
        self.metrics.increment("records_processed_total", status=outcome.status)
        return outcome
