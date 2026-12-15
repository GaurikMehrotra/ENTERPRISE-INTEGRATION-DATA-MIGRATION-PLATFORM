"""Pagination strategies for HTTP sources (declarative, serializable)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from ..paths import MISSING, get_path
from ..sync.primitives import Cursor


class NoPagination(BaseModel):
    type: Literal["none"] = "none"

    def first(self, cursor: Cursor | None, page_size: int) -> dict[str, Any]:
        return {}

    def next(self, cursor: Cursor | None, body: Any, count: int, page_size: int) -> tuple[Cursor | None, dict[str, Any] | None]:
        return None, None


class PageNumberPagination(BaseModel):
    type: Literal["page_number"] = "page_number"
    page_param: str = "page"
    size_param: str = "page_size"
    start_page: int = 1
    total_pages_path: str | None = None

    def first(self, cursor: Cursor | None, page_size: int) -> dict[str, Any]:
        page = int(cursor.value) if cursor and cursor.kind == "page" and cursor.value else self.start_page
        return {self.page_param: page, self.size_param: page_size}

    def next(self, cursor: Cursor | None, body: Any, count: int, page_size: int) -> tuple[Cursor | None, dict[str, Any] | None]:
        page = int(cursor.value) if cursor and cursor.kind == "page" and cursor.value else self.start_page
        nxt = page + 1
        if self.total_pages_path:
            total = get_path(body, self.total_pages_path)
            if total is not MISSING and isinstance(total, int) and nxt > total:
                return Cursor(kind="page", value=nxt), None
        if count < page_size:
            return Cursor(kind="page", value=nxt), None
        return Cursor(kind="page", value=nxt), {self.page_param: nxt, self.size_param: page_size}


class OffsetPagination(BaseModel):
    type: Literal["offset"] = "offset"
    offset_param: str = "offset"
    limit_param: str = "limit"

    def first(self, cursor: Cursor | None, page_size: int) -> dict[str, Any]:
        off = int(cursor.value) if cursor and cursor.kind == "offset" and cursor.value else 0
        return {self.offset_param: off, self.limit_param: page_size}

    def next(self, cursor: Cursor | None, body: Any, count: int, page_size: int) -> tuple[Cursor | None, dict[str, Any] | None]:
        off = (int(cursor.value) if cursor and cursor.kind == "offset" and cursor.value else 0) + count
        c = Cursor(kind="offset", value=off)
        return c, (None if count < page_size else {self.offset_param: off, self.limit_param: page_size})


class TokenPagination(BaseModel):
    type: Literal["token"] = "token"
    token_param: str = "cursor"  # noqa: S105 - query parameter name, not a secret
    size_param: str = "limit"
    next_token_path: str = "next_cursor"  # noqa: S105 - response field path, not a secret

    def first(self, cursor: Cursor | None, page_size: int) -> dict[str, Any]:
        p: dict[str, Any] = {self.size_param: page_size}
        if cursor and cursor.kind == "token" and cursor.value:
            p[self.token_param] = cursor.value
        return p

    def next(self, cursor: Cursor | None, body: Any, count: int, page_size: int) -> tuple[Cursor | None, dict[str, Any] | None]:
        tok = get_path(body, self.next_token_path)
        if tok is MISSING or not tok:
            return cursor, None
        return Cursor(kind="token", value=str(tok)), {self.token_param: str(tok), self.size_param: page_size}


PaginationStrategy = Annotated[
    NoPagination | PageNumberPagination | OffsetPagination | TokenPagination, Field(discriminator="type")
]
