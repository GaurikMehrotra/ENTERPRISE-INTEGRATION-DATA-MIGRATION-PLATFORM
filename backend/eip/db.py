"""Async database engine/session with tenant binding for PostgreSQL row-level security.

``session.info["org_id"]`` is applied with ``set_config('app.current_org', ..., true)`` at the
start of *every* transaction the session begins, so RLS policies see the right tenant even
across commits. With no org bound, tenant tables return no rows.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from .config import get_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def engine() -> AsyncEngine:
    global _engine, _sessionmaker
    if _engine is None:
        s = get_settings()
        _engine = create_async_engine(s.database_url, pool_size=s.db_pool_size, max_overflow=s.db_pool_size,
                                      pool_pre_ping=True)
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def sessionmaker() -> async_sessionmaker[AsyncSession]:
    engine()
    if _sessionmaker is None:
        raise RuntimeError("database engine was not initialised")
    return _sessionmaker


@event.listens_for(Session, "after_begin")
def _bind_tenant(session: Session, transaction, connection) -> None:
    org = session.info.get("org_id")
    connection.execute(text("select set_config('app.current_org', :org, true)"), {"org": str(org) if org else ""})


def bind_org(session: AsyncSession, org_id: uuid.UUID | str | None) -> None:
    """Bind tenant for subsequent transactions. Call before the first query (or commit after)."""
    session.sync_session.info["org_id"] = str(org_id) if org_id else None


@asynccontextmanager
async def org_session(org_id: uuid.UUID | str | None) -> AsyncIterator[AsyncSession]:
    async with sessionmaker()() as s:
        bind_org(s, org_id)
        try:
            yield s
        except BaseException:
            await s.rollback()
            raise


async def get_db() -> AsyncIterator[AsyncSession]:
    async with sessionmaker()() as s:
        try:
            yield s
        except BaseException:
            await s.rollback()
            raise
