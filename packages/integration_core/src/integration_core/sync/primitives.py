"""Idempotency keys, deduplication, cursors, batching, rate limiting, DLQ and replay policies."""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import AsyncIterator, Iterable, Iterator
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, Field

from ..errors import QUARANTINE_CATEGORIES, TRANSIENT_CATEGORIES, ErrorCategory, SyncError

T = TypeVar("T")


# ---------------------------------------------------------------- idempotency
def make_idempotency_key(*, tenant_id: str, connector_id: str, entity: str, external_id: str,
                         discriminator: str) -> str:
    """Stable key for one *write intent*.

    ``discriminator`` distinguishes intents for the same record: use the record's content
    hash for batch syncs (same content => same key => no duplicate write) or the inbound
    event id for event-driven syncs (duplicate delivery => same key).
    """
    parts = [tenant_id, connector_id, entity, external_id, discriminator]
    if any("\x1f" in p for p in parts):
        raise ValueError("Idempotency key parts must not contain the unit separator")
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


class IdempotencyStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


@runtime_checkable
class IdempotencyStore(Protocol):
    """Durable store. ``claim`` must be atomic (e.g. INSERT ... ON CONFLICT DO NOTHING)."""

    async def claim(self, key: str) -> bool:
        """True if this caller now owns the key; False if already completed by someone."""

    async def complete(self, key: str, result: dict[str, Any]) -> None: ...

    async def release(self, key: str) -> None:
        """Give up ownership after a failure so a retry/replay can claim again."""


class InMemoryIdempotencyStore:
    def __init__(self) -> None:
        self._data: dict[str, tuple[IdempotencyStatus, dict[str, Any] | None]] = {}

    async def claim(self, key: str) -> bool:
        if key in self._data:
            return False
        self._data[key] = (IdempotencyStatus.IN_PROGRESS, None)
        return True

    async def complete(self, key: str, result: dict[str, Any]) -> None:
        self._data[key] = (IdempotencyStatus.COMPLETED, result)

    async def release(self, key: str) -> None:
        if self._data.get(key, (None,))[0] == IdempotencyStatus.IN_PROGRESS:
            del self._data[key]


# ---------------------------------------------------------------- dedup
class BatchDeduplicator:
    """Detect duplicates of the same external id inside one run (keep the newest)."""

    def __init__(self) -> None:
        self._seen: dict[str, str] = {}  # external_id -> content hash

    def check(self, external_id: str, content_hash: str) -> Literal["new", "identical", "changed"]:
        prev = self._seen.get(external_id)
        self._seen[external_id] = content_hash
        if prev is None:
            return "new"
        return "identical" if prev == content_hash else "changed"


# ---------------------------------------------------------------- cursors / checkpoints
class Cursor(BaseModel):
    """Opaque resume point. ``kind`` tells connectors how to interpret ``value``."""

    kind: Literal["offset", "page", "token", "timestamp", "composite"] = "offset"
    value: Any = None
    high_watermark: str | None = None   # for incremental syncs: max(updated_at) seen

    def advanced(self, **changes: Any) -> Cursor:
        return self.model_copy(update=changes)


@runtime_checkable
class CursorStore(Protocol):
    """Persist cursors *in the same transaction* as the batch results they cover."""

    async def load(self, scope: str) -> Cursor | None: ...

    async def save(self, scope: str, cursor: Cursor) -> None: ...


# ---------------------------------------------------------------- batching
def chunked(items: Iterable[T], size: int) -> Iterator[list[T]]:
    if size < 1:
        raise ValueError("chunk size must be >= 1")
    buf: list[T] = []
    for it in items:
        buf.append(it)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf


async def achunked(items: AsyncIterator[T], size: int) -> AsyncIterator[list[T]]:
    if size < 1:
        raise ValueError("chunk size must be >= 1")
    buf: list[T] = []
    async for it in items:
        buf.append(it)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf


class BatchStats(BaseModel):
    total: int = 0
    succeeded: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    duplicates: int = 0
    stale: int = 0
    quarantined: int = 0
    dead_lettered: int = 0
    conflicts: int = 0
    retries: int = 0
    rate_limited: int = 0

    def add(self, other: BatchStats) -> BatchStats:
        return BatchStats(**{k: getattr(self, k) + getattr(other, k) for k in BatchStats.model_fields})


# ---------------------------------------------------------------- rate limiting
class TokenBucket:
    """Client-side limiter to stay under a known external quota (per connector instance)."""

    def __init__(self, rate_per_sec: float, burst: int | None = None) -> None:
        if rate_per_sec <= 0:
            raise ValueError("rate must be positive")
        self.rate = rate_per_sec
        self.capacity = burst or max(1, int(rate_per_sec))
        self._tokens = float(self.capacity)
        self._last = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> float:
        """Wait for a token; returns seconds waited."""
        waited = 0.0
        async with self._lock:
            while True:
                now = time.monotonic()
                self._tokens = min(self.capacity, self._tokens + (now - self._last) * self.rate)
                self._last = now
                if self._tokens >= 1:
                    self._tokens -= 1
                    return waited
                need = (1 - self._tokens) / self.rate
                waited += need
                await asyncio.sleep(need)


# ---------------------------------------------------------------- dead letters / replay
class DeadLetter(BaseModel):
    tenant_id: str
    job_id: str | None = None
    record_ref: str              # app-specific id of the stored record/result
    external_id: str | None = None
    error: SyncError
    attempts: int
    replay_eligible: bool
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


@runtime_checkable
class DeadLetterSink(Protocol):
    async def put(self, letter: DeadLetter) -> None: ...


class ReplayPolicy(BaseModel):
    """Decides whether a failed record may be replayed by an operator."""

    replayable_categories: set[ErrorCategory] = Field(
        default_factory=lambda: set(TRANSIENT_CATEGORIES) | {ErrorCategory.AUTHENTICATION,
                                                             ErrorCategory.CONFIGURATION})
    max_replays: int = Field(default=5, ge=0, le=100)

    def is_eligible(self, category: ErrorCategory, replay_count: int = 0) -> tuple[bool, str]:
        if replay_count >= self.max_replays:
            return False, f"Replay limit of {self.max_replays} reached"
        if category in QUARANTINE_CATEGORIES:
            return False, "Data errors must be fixed (mapping/source) and reprocessed, not replayed"
        if category not in self.replayable_categories:
            return False, f"Errors of category '{category}' are not replayable"
        return True, "eligible"


def classify_outcome_destination(category: ErrorCategory) -> Literal["quarantine", "dead_letter", "conflict", "skip"]:
    if category in QUARANTINE_CATEGORIES:
        return "quarantine"
    if category == ErrorCategory.CONFLICT:
        return "conflict"
    if category == ErrorCategory.DUPLICATE:
        return "skip"
    return "dead_letter"
