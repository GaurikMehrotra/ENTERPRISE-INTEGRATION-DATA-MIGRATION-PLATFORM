"""Uploaded files kept in PostgreSQL, for hosts whose disks are temporary or not shared between the API and the
worker (for example one free web service). Same contract and tenant checks as ``LocalObjectStore``; the table is
also under row-level security, so a key from another tenant cannot be read even if a check were missed.

Files are capped by ``EIP_MAX_UPLOAD_MB``; this is meant for CSV imports of demo size, not bulk storage.
"""

from __future__ import annotations

import hashlib
import io
import re
import threading
import uuid
from typing import BinaryIO

from integration_core.errors import SecurityViolation
from sqlalchemy import Engine, create_engine, text

from ..config import get_settings

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_engine: Engine | None = None
_lock = threading.Lock()


def _db() -> Engine:
    global _engine
    with _lock:
        if _engine is None:
            _engine = create_engine(get_settings().sync_database_url, pool_size=2, max_overflow=2, pool_pre_ping=True)
    return _engine


def _check(tenant_id: str, key: str) -> None:
    parts = key.split("/")
    if len(parts) != 2 or parts[0] != tenant_id or not all(_SAFE_SEGMENT.match(p) for p in parts):
        raise SecurityViolation("Object key does not belong to this tenant")


class DatabaseObjectStore:
    """Object store in the ``object_blobs`` table; keys are ``<tenant>/<uuid><suffix>``."""

    def put(self, tenant_id: str, stream: BinaryIO, *, suffix: str = "", max_bytes: int | None = None) -> tuple[str, int, str]:
        if not _SAFE_SEGMENT.match(tenant_id) or (suffix and not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix)):
            raise SecurityViolation("Invalid tenant or suffix")
        buf = io.BytesIO()
        h = hashlib.sha256()
        while chunk := stream.read(1024 * 1024):
            if max_bytes is not None and buf.tell() + len(chunk) > max_bytes:
                raise SecurityViolation(f"File exceeds the {max_bytes // (1024 * 1024)} MB limit")
            h.update(chunk)
            buf.write(chunk)
        key = f"{tenant_id}/{uuid.uuid4().hex}{suffix}"
        with _db().begin() as c:
            c.execute(text("select set_config('app.current_org', :org, true)"), {"org": tenant_id})
            c.execute(text("INSERT INTO object_blobs (key, org_id, size_bytes, sha256, data) "
                           "VALUES (:k, CAST(:org AS uuid), :n, :h, :d)"),
                      {"k": key, "org": tenant_id, "n": buf.tell(), "h": h.hexdigest(), "d": buf.getvalue()})
        return key, buf.tell(), h.hexdigest()

    def open(self, tenant_id: str, key: str) -> BinaryIO:
        _check(tenant_id, key)
        with _db().begin() as c:
            c.execute(text("select set_config('app.current_org', :org, true)"), {"org": tenant_id})
            data = c.execute(text("SELECT data FROM object_blobs WHERE key = :k"), {"k": key}).scalar()
        if data is None:
            raise FileNotFoundError(key)
        return io.BytesIO(bytes(data))

    def delete(self, tenant_id: str, key: str) -> None:
        _check(tenant_id, key)
        with _db().begin() as c:
            c.execute(text("select set_config('app.current_org', :org, true)"), {"org": tenant_id})
            c.execute(text("DELETE FROM object_blobs WHERE key = :k"), {"k": key})
