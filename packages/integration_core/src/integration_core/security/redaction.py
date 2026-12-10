"""Secret redaction for logs, audit details, error payloads and stored headers."""

from __future__ import annotations

import logging
import re
from typing import Any

REDACTED = "***REDACTED***"

SENSITIVE_KEY_PATTERN = re.compile(
    r"(pass(word)?|secret|token|api[_-]?key|authorization|auth|cookie|credential|private[_-]?key|"
    r"signature|client[_-]?secret|refresh|session|bearer|ssn|card[_-]?number|iban|account[_-]?number)",
    re.IGNORECASE,
)
_INLINE_PATTERNS = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-._~+/]+=*"),
    re.compile(r"(?i)((?:api[_-]?key|token|secret|password)\s*[=:]\s*)[^\s&,;\"']+"),
]


def is_sensitive_key(key: str) -> bool:
    return bool(SENSITIVE_KEY_PATTERN.search(key))


def redact_text(text: str) -> str:
    for p in _INLINE_PATTERNS:
        text = p.sub(lambda m: m.group(1) + REDACTED, text)
    return text


def redact(value: Any, *, extra_keys: set[str] | None = None, _depth: int = 0) -> Any:
    """Return a deep copy of ``value`` with sensitive keys masked and inline secrets scrubbed."""
    if _depth > 12:
        return "…"
    extra = {k.lower() for k in (extra_keys or set())}
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            ks = str(k)
            if is_sensitive_key(ks) or ks.lower() in extra:
                out[ks] = REDACTED if v not in (None, "") else v
            else:
                out[ks] = redact(v, extra_keys=extra_keys, _depth=_depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact(v, extra_keys=extra_keys, _depth=_depth + 1) for v in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


class RedactingFilter(logging.Filter):
    """Logging filter that scrubs secrets from messages and structured ``extra`` fields."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_text(record.msg)
        if record.args:
            record.args = tuple(redact(a) if isinstance(a, (dict, list, str)) else a for a in
                                (record.args if isinstance(record.args, tuple) else (record.args,)))
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            record.fields = redact(fields)
        return True
