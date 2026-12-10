"""Dotted-path access for nested dicts/lists, e.g. ``address.lines[0]``.

Paths are parsed with a strict grammar (identifiers, ``.`` and ``[n]``); nothing is
evaluated, so user-supplied paths are safe.
"""

from __future__ import annotations

import re
from typing import Any

_TOKEN = re.compile(r"([^.\[\]]+)|\[(\d+)\]")
_VALID = re.compile(r"^[^.\[\]]+(\[\d+\])*(\.[^.\[\]]+(\[\d+\])*)*$")

MISSING = object()


def parse_path(path: str) -> list[str | int]:
    if not path or len(path) > 256 or not _VALID.match(path):
        raise ValueError(f"Invalid field path: {path!r}")
    parts: list[str | int] = []
    for name, idx in _TOKEN.findall(path):
        parts.append(int(idx) if idx else name)
    return parts


def get_path(data: Any, path: str, default: Any = MISSING) -> Any:
    cur = data
    for part in parse_path(path):
        if isinstance(part, int):
            if isinstance(cur, list) and -len(cur) <= part < len(cur):
                cur = cur[part]
            else:
                return default
        elif isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def set_path(data: dict[str, Any], path: str, value: Any) -> None:
    parts = parse_path(path)
    cur: Any = data
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        nxt = None if last else parts[i + 1]
        if isinstance(part, int):
            if not isinstance(cur, list):
                raise ValueError(f"Path {path!r} indexes a non-list")
            while len(cur) <= part:
                cur.append(None)
            if last:
                cur[part] = value
            else:
                if cur[part] is None:
                    cur[part] = [] if isinstance(nxt, int) else {}
                cur = cur[part]
        else:
            if last:
                cur[part] = value
            else:
                if part not in cur or cur[part] is None:
                    cur[part] = [] if isinstance(nxt, int) else {}
                cur = cur[part]


def flatten_paths(data: Any, prefix: str = "", max_depth: int = 6) -> dict[str, Any]:
    """Return leaf paths -> values; used to discover source fields from sample records."""
    out: dict[str, Any] = {}
    if max_depth < 0:
        return out
    if isinstance(data, dict):
        for k, v in data.items():
            p = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, (dict, list)) and v:
                out.update(flatten_paths(v, p, max_depth - 1))
            else:
                out[p] = v
    elif isinstance(data, list):
        for i, v in enumerate(data[:3]):
            p = f"{prefix}[{i}]"
            if isinstance(v, (dict, list)) and v:
                out.update(flatten_paths(v, p, max_depth - 1))
            else:
                out[p] = v
    return out

__all__ = [
    "MISSING",
    "parse_path",
    "get_path",
    "set_path",
    "flatten_paths",
]
