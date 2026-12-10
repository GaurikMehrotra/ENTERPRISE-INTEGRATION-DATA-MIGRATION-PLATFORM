"""Shared helpers: pagination, serialization, redaction of record payloads."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Generic, TypeVar

from typing import Annotated

from fastapi import Depends, Query
from pydantic import BaseModel
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from integration_core.security import redact

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int


class PageParams:
    def __init__(self, page: int = Query(1, ge=1, le=100000), page_size: int = Query(25, ge=1, le=200)) -> None:
        self.page, self.page_size = page, page_size


Pg = Annotated[PageParams, Depends(PageParams)]


async def paginate(db: AsyncSession, stmt: Select, p: PageParams) -> tuple[list[Any], int]:
    total = (await db.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))).scalar_one()
    rows = (await db.execute(stmt.offset((p.page - 1) * p.page_size).limit(p.page_size))).scalars().all()
    return list(rows), total


def page_out(items: list[Any], total: int, p: PageParams) -> dict[str, Any]:
    return {"items": items, "total": total, "page": p.page, "page_size": p.page_size}


def ser(obj: Any, fields: list[str], **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in fields:
        v = getattr(obj, f)
        if isinstance(v, uuid.UUID):
            v = str(v)
        elif isinstance(v, datetime):
            v = v.isoformat()
        out[f] = v
    out.update(extra)
    return out


def safe_payload(data: Any) -> Any:
    """Payloads shown to operators: secrets/sensitive keys are masked."""
    return redact(data)
