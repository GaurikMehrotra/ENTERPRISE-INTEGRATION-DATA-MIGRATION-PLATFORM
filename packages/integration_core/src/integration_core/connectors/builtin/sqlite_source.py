"""Read-only SQL source over SQLite (simulated legacy database).

Queries are built from validated identifiers (checked against the live schema) — no
free-form SQL. Keyset pagination on (updated_at, id) supports incremental sync.
"""

from __future__ import annotations

import asyncio
import os
import re
import sqlite3
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from ...errors import ConfigurationError, SecurityViolation
from ...sync.primitives import Cursor
from ..base import (
    Capability,
    ConnectorKind,
    ConnectorSpec,
    EntityDescriptor,
    FieldDescriptor,
    RawRecord,
    SourceConnector,
    SourcePage,
)
from ..registry import register_connector

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


class SqlTableSpec(BaseModel):
    entity: str = Field(pattern=r"^[a-z][a-z0-9_]{0,48}$")
    table: str
    id_column: str
    updated_at_column: str | None = None
    columns: list[str] | None = Field(default=None, description="Subset of columns; default all")
    where_equals: dict[str, str | int] = Field(default_factory=dict, description="Optional fixed filters")


class SqliteSourceConfig(BaseModel):
    database: str = Field(description="File name inside the server's permitted SQLite directory")
    tables: list[SqlTableSpec] = Field(min_length=1, max_length=50)


def _ts(v: Any) -> datetime | None:
    if v in (None, ""):
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


@register_connector
class SqliteSourceConnector(SourceConnector):
    spec = ConnectorSpec(
        type="legacy_sql", display_name="Legacy SQL Database (SQLite)", kind=ConnectorKind.SOURCE,
        config_model=SqliteSourceConfig,
        capabilities=frozenset({Capability.READ, Capability.PAGINATION, Capability.INCREMENTAL,
                                Capability.SCHEMA_DISCOVERY}),
        description="Read-only, chunked reads from a legacy SQL database using safe query templates.",
    )
    config: SqliteSourceConfig

    def _db_path(self) -> str:
        root = self.runtime.sqlite_root
        if not root:
            raise ConfigurationError("SQLite sources are not enabled on this server")
        name = self.config.database
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}\.(sqlite|sqlite3|db)", name):
            raise SecurityViolation("Database name must be a plain .sqlite/.db file name")
        path = os.path.realpath(os.path.join(root, name))
        if os.path.dirname(path) != os.path.realpath(root) or not os.path.isfile(path):
            raise ConfigurationError(f"Database '{name}' was not found")
        return path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(f"file:{self._db_path()}?mode=ro", uri=True, timeout=5)
        conn.execute("PRAGMA query_only = ON")
        conn.row_factory = sqlite3.Row
        return conn

    def _table(self, entity: str) -> SqlTableSpec:
        for t in self.config.tables:
            if t.entity == entity:
                return t
        raise ConfigurationError(f"Entity '{entity}' is not configured")

    @staticmethod
    def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
        if not _IDENT.match(table):
            raise SecurityViolation("Invalid table name")
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
        if not cols:
            raise ConfigurationError(f"Table '{table}' does not exist")
        return cols

    def _check_spec(self, conn: sqlite3.Connection, t: SqlTableSpec) -> list[str]:
        cols = self._columns(conn, t.table)
        wanted = t.columns or cols
        for c in [*wanted, t.id_column, *( [t.updated_at_column] if t.updated_at_column else []), *t.where_equals]:
            if not _IDENT.match(c) or c not in cols:
                raise ConfigurationError(f"Column '{c}' does not exist in '{t.table}'")
        return list(dict.fromkeys([t.id_column, *wanted]))

    async def _probe(self) -> str | None:
        def run() -> str:
            with self._connect() as conn:
                for t in self.config.tables:
                    self._check_spec(conn, t)
                return f"{len(self.config.tables)} table(s) readable"

        return await asyncio.to_thread(run)

    async def list_entities(self) -> list[EntityDescriptor]:
        def run() -> list[EntityDescriptor]:
            out = []
            with self._connect() as conn:
                for t in self.config.tables:
                    cols = self._check_spec(conn, t)
                    # t.table was validated by _check_spec (identifier regex + must exist in the database).
                    sample = conn.execute(f'SELECT * FROM "{t.table}" LIMIT 1').fetchone()  # noqa: S608
                    types = {r[1]: (r[2] or "TEXT").lower() for r in conn.execute(f'PRAGMA table_info("{t.table}")')}
                    out.append(EntityDescriptor(
                        name=t.entity, description=f"Table {t.table}", supports_incremental=bool(t.updated_at_column),
                        fields=[FieldDescriptor(path=c, type=types.get(c, "text"),
                                                sample=(sample[c] if sample is not None else None)) for c in cols]))
            return out

        return await asyncio.to_thread(run)

    async def fetch(self, entity: str, cursor: Cursor | None, batch_size: int) -> AsyncIterator[SourcePage]:
        t = self._table(entity)
        state = dict(cursor.value) if cursor and cursor.kind == "composite" and isinstance(cursor.value, dict) else {}
        hw = cursor.high_watermark if cursor else None
        while True:
            def run(state: dict[str, Any] = state) -> list[sqlite3.Row]:
                with self._connect() as conn:
                    cols = self._check_spec(conn, t)
                    sel = ", ".join(f'"{c}"' for c in cols + ([t.updated_at_column] if t.updated_at_column
                                                               and t.updated_at_column not in cols else []))
                    where, args = [], []
                    for k, v in t.where_equals.items():
                        where.append(f'"{k}" = ?')
                        args.append(v)
                    if t.updated_at_column:
                        order = f'"{t.updated_at_column}", "{t.id_column}"'
                        if "u" in state:
                            where.append(f'("{t.updated_at_column}", "{t.id_column}") > (?, ?)')
                            args += [state["u"], state["i"]]
                    else:
                        order = f'"{t.id_column}"'
                        if "i" in state:
                            where.append(f'"{t.id_column}" > ?')
                            args.append(state["i"])
                    # Every identifier in this statement passed _check_spec (identifier regex + must be a real
                    # column/table); all values are bound parameters.
                    sql = (f'SELECT {sel} FROM "{t.table}"'  # noqa: S608
                           + (f" WHERE {' AND '.join(where)}" if where else "") + f" ORDER BY {order} LIMIT ?")
                    return conn.execute(sql, [*args, batch_size]).fetchall()

            rows = await asyncio.to_thread(run)
            records = []
            for r in rows:
                d = dict(r)
                rid = d[t.id_column]
                upd = d.get(t.updated_at_column) if t.updated_at_column else None
                records.append(RawRecord(external_id=str(rid), data=d, updated_at=_ts(upd),
                                         source_ref=f"{self.config.database}:{t.table}#{t.id_column}={rid}"))
                state = {"i": rid, **({"u": upd} if t.updated_at_column else {})}
                if upd is not None and (hw is None or str(upd) > hw):
                    hw = str(upd)
            more = len(rows) == batch_size
            yield SourcePage(records=records, cursor=Cursor(kind="composite", value=state, high_watermark=hw),
                             has_more=more)
            if not more:
                return
