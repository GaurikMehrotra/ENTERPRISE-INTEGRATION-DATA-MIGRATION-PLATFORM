"""Synchronization primitives: idempotency, retries, cursors, DLQ, conflicts, reconciliation, pipeline."""

from .conflicts import ConflictDecision, ConflictPolicy, FieldConflict, detect_conflicts, resolve_conflicts
from .primitives import (
    BatchDeduplicator,
    BatchStats,
    Cursor,
    CursorStore,
    DeadLetter,
    DeadLetterSink,
    IdempotencyStore,
    InMemoryIdempotencyStore,
    ReplayPolicy,
    TokenBucket,
    achunked,
    chunked,
    classify_outcome_destination,
    make_idempotency_key,
)
from .reconciliation import Discrepancy, ReconciliationLedger, ReconciliationReport
from .retry import AttemptRecord, RetryPolicy, TimeoutPolicy, parse_retry_after, retry_async

__all__ = [
    "AttemptRecord", "BatchDeduplicator", "BatchStats", "ConflictDecision", "ConflictPolicy", "Cursor",
    "CursorStore", "DeadLetter", "DeadLetterSink", "Discrepancy", "FieldConflict", "IdempotencyStore",
    "InMemoryIdempotencyStore", "OutcomeStatus", "PipelineConfig", "ReconciliationLedger", "ReconciliationReport",
    "RecordOutcome", "RecordProcessor", "RecordState", "RecordStateStore", "ReplayPolicy", "RetryPolicy",
    "TimeoutPolicy", "TokenBucket", "achunked", "chunked", "classify_outcome_destination", "detect_conflicts",
    "make_idempotency_key", "parse_retry_after", "resolve_conflicts", "retry_async",
]

_PIPELINE = {"OutcomeStatus", "PipelineConfig", "RecordOutcome", "RecordProcessor", "RecordState", "RecordStateStore"}


def __getattr__(name: str):  # lazy: pipeline depends on connectors, which depend on sync primitives
    if name in _PIPELINE:
        from . import pipeline

        return getattr(pipeline, name)
    raise AttributeError(name)
