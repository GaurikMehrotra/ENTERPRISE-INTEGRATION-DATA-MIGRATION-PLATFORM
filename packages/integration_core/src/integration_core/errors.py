"""Structured integration errors.

Every failure raised by connectors and pipeline stages is classified into an
:class:`ErrorCategory`. The category, not the exception type, drives retry,
dead-letter and replay decisions, so callers never have to parse messages.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class ErrorCategory(StrEnum):
    VALIDATION = "validation"            # record content is invalid -> quarantine
    MAPPING = "mapping"                  # transformation/mapping failed -> quarantine
    MALFORMED = "malformed"              # source row could not be parsed -> quarantine
    DUPLICATE = "duplicate"              # already processed -> skip
    CONFLICT = "conflict"                # source/target disagreement -> conflict queue
    TRANSIENT = "transient"              # network blip, 5xx -> retry
    RATE_LIMITED = "rate_limited"        # 429 / quota -> retry after delay
    TIMEOUT = "timeout"                  # request timed out -> retry
    AUTHENTICATION = "authentication"    # bad/expired credentials -> permanent until fixed
    AUTHORIZATION = "authorization"      # forbidden -> permanent
    TARGET_REJECTED = "target_rejected"  # target returned 4xx for the payload -> permanent
    CONFIGURATION = "configuration"      # connector misconfigured -> permanent
    SECURITY = "security"                # URL policy / signature violation -> permanent
    INTERNAL = "internal"                # unexpected bug -> permanent


TRANSIENT_CATEGORIES: frozenset[ErrorCategory] = frozenset(
    {ErrorCategory.TRANSIENT, ErrorCategory.RATE_LIMITED, ErrorCategory.TIMEOUT}
)
QUARANTINE_CATEGORIES: frozenset[ErrorCategory] = frozenset(
    {ErrorCategory.VALIDATION, ErrorCategory.MAPPING, ErrorCategory.MALFORMED}
)


class IntegrationError(Exception):
    """Base error. ``safe_message`` must never contain secrets or raw payloads."""

    category: ErrorCategory = ErrorCategory.INTERNAL

    def __init__(
        self,
        safe_message: str,
        *,
        category: ErrorCategory | None = None,
        details: dict[str, Any] | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(safe_message)
        self.safe_message = safe_message
        if category is not None:
            self.category = category
        self.details = details or {}
        self.retry_after = retry_after

    @property
    def is_transient(self) -> bool:
        return self.category in TRANSIENT_CATEGORIES

    def to_sync_error(self, **context: Any) -> "SyncError":
        return SyncError(
            category=self.category,
            message=self.safe_message,
            details=self.details,
            retry_after=self.retry_after,
            **context,
        )


class TransientError(IntegrationError):
    category = ErrorCategory.TRANSIENT


class RateLimitedError(IntegrationError):
    category = ErrorCategory.RATE_LIMITED


class TimeoutError_(IntegrationError):  # noqa: N801 - avoid shadowing builtin TimeoutError
    category = ErrorCategory.TIMEOUT


class PermanentError(IntegrationError):
    category = ErrorCategory.TARGET_REJECTED


class AuthenticationError(IntegrationError):
    category = ErrorCategory.AUTHENTICATION


class ConfigurationError(IntegrationError):
    category = ErrorCategory.CONFIGURATION


class SecurityViolation(IntegrationError):
    category = ErrorCategory.SECURITY


class MalformedRecordError(IntegrationError):
    category = ErrorCategory.MALFORMED


class SyncError(BaseModel):
    """Serializable error description persisted alongside records, batches and DLQ entries."""

    category: ErrorCategory
    message: str
    path: str | None = None
    code: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    retry_after: float | None = None
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def is_transient(self) -> bool:
        return self.category in TRANSIENT_CATEGORIES


def classify_exception(exc: BaseException) -> IntegrationError:
    """Convert any exception into an IntegrationError without leaking internals."""
    if isinstance(exc, IntegrationError):
        return exc
    import asyncio

    import httpx

    if isinstance(exc, (asyncio.TimeoutError, httpx.TimeoutException)):
        return TimeoutError_("Request timed out")
    if isinstance(exc, httpx.TransportError):
        return TransientError("Network error while contacting remote system")
    return IntegrationError("Unexpected internal error", category=ErrorCategory.INTERNAL,
                            details={"type": type(exc).__name__})

__all__ = [
    "ErrorCategory",
    "TRANSIENT_CATEGORIES",
    "QUARANTINE_CATEGORIES",
    "IntegrationError",
    "TransientError",
    "RateLimitedError",
    "TimeoutError_",
    "PermanentError",
    "AuthenticationError",
    "ConfigurationError",
    "SecurityViolation",
    "MalformedRecordError",
    "SyncError",
    "classify_exception",
]
