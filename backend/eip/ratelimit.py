"""Fixed-window rate limiting in Redis with an in-process fallback if Redis is unavailable."""

from __future__ import annotations

import logging
import time
from collections import defaultdict

import redis.asyncio as aioredis

from .api_errors import APIError
from .config import get_settings

log = logging.getLogger("eip.ratelimit")
_redis: aioredis.Redis | None = None
_local: dict[str, tuple[int, int]] = defaultdict(lambda: (0, 0))
_redis_down_until = 0.0


def redis_client() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(get_settings().redis_url, socket_timeout=0.5, socket_connect_timeout=0.5)
    return _redis


async def hit(bucket: str, limit: int, window_seconds: int = 60) -> tuple[bool, int]:
    """Returns (allowed, retry_after_seconds)."""
    global _redis_down_until
    window = int(time.time() // window_seconds)
    key = f"rl:{bucket}:{window}"
    retry_after = window_seconds - int(time.time() % window_seconds)
    if time.monotonic() > _redis_down_until:
        try:
            r = redis_client()
            pipe = r.pipeline()
            pipe.incr(key)
            pipe.expire(key, window_seconds + 1)
            count, _ = await pipe.execute()
            return int(count) <= limit, retry_after
        except Exception:  # noqa: BLE001
            log.warning("Redis unavailable; using in-process rate limiting")
            _redis_down_until = time.monotonic() + 30
    w, c = _local[bucket]
    c = c + 1 if w == window else 1
    _local[bucket] = (window, c)
    return c <= limit, retry_after


async def enforce(bucket: str, limit: int, window_seconds: int = 60) -> None:
    ok, _retry_after = await hit(bucket, limit, window_seconds)
    if not ok:
        raise APIError(429, "rate_limited", "Too many requests; slow down")
