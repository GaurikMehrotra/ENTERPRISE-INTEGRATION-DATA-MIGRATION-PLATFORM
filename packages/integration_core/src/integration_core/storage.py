"""Object-storage abstraction for uploaded files, imports and exports (tenant-prefixed keys)."""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from pathlib import Path
from typing import BinaryIO, Protocol, runtime_checkable

from .errors import SecurityViolation

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


@runtime_checkable
class ObjectStore(Protocol):
    def put(self, tenant_id: str, stream: BinaryIO, *, suffix: str = "", max_bytes: int | None = None) -> tuple[str, int, str]:
        """Store a stream. Returns (key, size, sha256). Raises if ``max_bytes`` exceeded."""

    def open(self, tenant_id: str, key: str) -> BinaryIO: ...

    def delete(self, tenant_id: str, key: str) -> None: ...


class LocalObjectStore:
    """Filesystem store rooted at ``root``; keys are ``<tenant>/<uuid><suffix>``.

    Tenant isolation: every operation checks the key is inside the caller's tenant prefix
    and resolves inside ``root`` (no path traversal, no symlink escape).
    """

    def __init__(self, root: str) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, tenant_id: str, key: str) -> Path:
        parts = key.split("/")
        if len(parts) != 2 or parts[0] != tenant_id or not all(_SAFE_SEGMENT.match(p) for p in parts):
            raise SecurityViolation("Object key does not belong to this tenant")
        p = (self.root / parts[0] / parts[1]).resolve()
        if self.root not in p.parents:
            raise SecurityViolation("Object key escapes storage root")
        return p

    def put(self, tenant_id: str, stream: BinaryIO, *, suffix: str = "", max_bytes: int | None = None) -> tuple[str, int, str]:
        if not _SAFE_SEGMENT.match(tenant_id) or (suffix and not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix)):
            raise SecurityViolation("Invalid tenant or suffix")
        key = f"{tenant_id}/{uuid.uuid4().hex}{suffix}"
        path = self._path(tenant_id, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        size = 0
        tmp = path.with_suffix(path.suffix + ".part")
        try:
            with open(tmp, "wb") as f:
                while chunk := stream.read(1024 * 1024):
                    size += len(chunk)
                    if max_bytes is not None and size > max_bytes:
                        raise SecurityViolation(f"File exceeds the {max_bytes // (1024 * 1024)} MB limit")
                    h.update(chunk)
                    f.write(chunk)
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()
        return key, size, h.hexdigest()

    def open(self, tenant_id: str, key: str) -> BinaryIO:
        return open(self._path(tenant_id, key), "rb")

    def delete(self, tenant_id: str, key: str) -> None:
        p = self._path(tenant_id, key)
        if p.exists():
            p.unlink()

__all__ = [
    "LocalObjectStore",
    "ObjectStore",
]
