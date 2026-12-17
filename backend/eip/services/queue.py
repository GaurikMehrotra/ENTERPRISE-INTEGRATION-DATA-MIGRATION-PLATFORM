"""PostgreSQL-backed task queue (transactional outbox).

Why not Celery: enqueueing happens in the *same transaction* as the domain change (job row,
inbound event), so there is no dual-write gap; claims use ``FOR UPDATE SKIP LOCKED``; leases
expire so a crashed worker's task is picked up again and resumed from its checkpoint.
Delivery is at-least-once; all handlers are idempotent.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .. import models as m

# Wakes a worker running in the same process (one-service hosting) as soon as work is queued, so it can back off
# while idle. Workers in other processes still find the task on their next queue check.
_wake = asyncio.Event()


def wake_event() -> asyncio.Event:
    return _wake


async def enqueue(db: AsyncSession, org_id: uuid.UUID, kind: str, payload: dict[str, Any], *,
                  dedupe_key: str | None = None, delay_seconds: float = 0) -> None:
    run_at = datetime.now(UTC) + timedelta(seconds=delay_seconds)
    stmt = insert(m.TaskQueue).values(org_id=org_id, kind=kind, payload=payload, dedupe_key=dedupe_key,
                                      run_at=run_at, status="queued")
    if dedupe_key:
        stmt = stmt.on_conflict_do_nothing(index_elements=["dedupe_key"],
                                           index_where=text("status in ('queued','running') and dedupe_key is not null"))
    await db.execute(stmt)
    _wake.set()


CLAIM_SQL = text("""
UPDATE task_queue SET status='running', attempts=attempts+1, locked_by=:worker,
       locked_until=now() + make_interval(secs => :lease)
WHERE id = (
  SELECT id FROM task_queue
  WHERE (status='queued' AND run_at <= now()) OR (status='running' AND locked_until < now())
  ORDER BY run_at FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING id, org_id, kind, payload, attempts
""")


async def claim(db: AsyncSession, worker: str, lease_seconds: int) -> dict[str, Any] | None:
    row = (await db.execute(CLAIM_SQL, {"worker": worker, "lease": lease_seconds})).mappings().first()
    await db.commit()
    return dict(row) if row else None


NEXT_DUE_SQL = text("""
SELECT EXTRACT(EPOCH FROM min(CASE WHEN status='queued' THEN run_at ELSE locked_until END) - now())
FROM task_queue WHERE status IN ('queued', 'running')
""")


async def seconds_until_next_due(db: AsyncSession) -> float | None:
    """Seconds until the next queued task is due (or a running lease expires); None when the queue is empty."""
    v = (await db.execute(NEXT_DUE_SQL)).scalar()
    await db.commit()
    return None if v is None else float(v)


async def heartbeat(db: AsyncSession, task_id: int, lease_seconds: int) -> None:
    await db.execute(text("UPDATE task_queue SET locked_until=now() + make_interval(secs => :l) WHERE id=:id"),
                     {"l": lease_seconds, "id": task_id})
    await db.commit()


async def finish(db: AsyncSession, task_id: int, *, error: str | None = None, retry_in: float | None = None) -> None:
    if retry_in is not None:
        await db.execute(text("UPDATE task_queue SET status='queued', locked_by=NULL, locked_until=NULL, "
                              "run_at=now() + make_interval(secs => :d), last_error=:e WHERE id=:id"),
                         {"d": retry_in, "e": error, "id": task_id})
    else:
        await db.execute(text("UPDATE task_queue SET status=:s, locked_until=NULL, last_error=:e WHERE id=:id"),
                         {"s": "failed" if error else "done", "e": error, "id": task_id})
    await db.commit()
