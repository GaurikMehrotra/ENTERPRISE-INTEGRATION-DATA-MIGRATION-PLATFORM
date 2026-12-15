"""Bounded retry with exponential backoff + full jitter, timeouts and rate-limit awareness."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import TypeVar

from pydantic import BaseModel, Field

from ..errors import ErrorCategory, IntegrationError, TimeoutError_, classify_exception

T = TypeVar("T")


class RetryPolicy(BaseModel):
    max_attempts: int = Field(default=4, ge=1, le=20)      # total attempts including the first
    base_delay: float = Field(default=0.5, ge=0, le=60)     # seconds
    max_delay: float = Field(default=30.0, ge=0, le=3600)
    multiplier: float = Field(default=2.0, ge=1, le=10)
    jitter: str = Field(default="full", pattern="^(full|none|equal)$")
    respect_retry_after: bool = True
    max_retry_after: float = Field(default=120.0, ge=0, le=3600)  # cap server-provided waits

    def backoff(self, attempt: int, rng: random.Random | None = None) -> float:
        """Delay before attempt ``attempt+1`` (attempt is 1-based count of attempts made)."""
        r = rng or random
        exp = min(self.max_delay, self.base_delay * (self.multiplier ** (attempt - 1)))
        if self.jitter == "full":
            return r.uniform(0, exp)
        if self.jitter == "equal":
            return exp / 2 + r.uniform(0, exp / 2)
        return exp

    def delay_for(self, attempt: int, error: IntegrationError, rng: random.Random | None = None) -> float:
        if (self.respect_retry_after and error.category == ErrorCategory.RATE_LIMITED
                and error.retry_after is not None):
            return min(self.max_retry_after, max(0.0, error.retry_after))
        return self.backoff(attempt, rng)


class TimeoutPolicy(BaseModel):
    connect: float = Field(default=5.0, gt=0, le=120)
    read: float = Field(default=30.0, gt=0, le=600)
    total: float = Field(default=60.0, gt=0, le=3600)


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(value)
        return max(0.0, (dt - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError):
        return None


@dataclass
class AttemptRecord:
    attempt: int
    error: IntegrationError | None
    delay: float


RetryCallback = Callable[[AttemptRecord], Awaitable[None]]


async def retry_async(
    fn: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    *,
    timeout: float | None = None,  # noqa: ASYNC109 - public API: per-attempt timeout
    on_retry: RetryCallback | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> tuple[T, int]:
    """Run ``fn`` until success, a permanent error, or ``max_attempts``.

    Returns (result, attempts). Raises the final classified :class:`IntegrationError`.
    Only transient categories (transient, rate_limited, timeout) are retried.
    """
    attempt = 0
    while True:
        attempt += 1
        try:
            if timeout is not None:
                try:
                    result = await asyncio.wait_for(fn(), timeout=timeout)
                except TimeoutError:
                    raise TimeoutError_(f"Operation exceeded {timeout:.0f}s timeout") from None
            else:
                result = await fn()
            return result, attempt
        except Exception as exc:  # noqa: BLE001 - classified below
            err = classify_exception(exc)
            if not err.is_transient or attempt >= policy.max_attempts:
                err.details.setdefault("attempts", attempt)
                raise err from None
            delay = policy.delay_for(attempt, err)
            if on_retry:
                await on_retry(AttemptRecord(attempt, err, delay))
            await sleep(delay)
