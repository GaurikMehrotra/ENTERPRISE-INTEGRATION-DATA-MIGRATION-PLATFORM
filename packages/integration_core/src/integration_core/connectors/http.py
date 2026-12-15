"""Shared HTTP plumbing for REST connectors: auth, SSRF policy, error classification."""

from __future__ import annotations

from typing import Any

import httpx

from ..errors import (
    AuthenticationError,
    ErrorCategory,
    IntegrationError,
    PermanentError,
    RateLimitedError,
    TransientError,
    classify_exception,
)
from ..observability import LifecycleEventType
from ..security.redaction import redact_text
from ..security.url_policy import guarded_request
from ..sync.primitives import TokenBucket
from ..sync.retry import parse_retry_after
from .base import Connector


def _safe_error_detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return ""
    if isinstance(body, dict):
        for k in ("error", "message", "detail", "code"):
            v = body.get(k)
            if isinstance(v, str):
                return redact_text(v)[:160]
    return ""


class HttpConnectorMixin:
    """Mixed into REST connectors. Requires ``self.config.base_url``/``timeout_seconds``
    /``rate_limit_per_second`` and a ``runtime``."""

    _client: httpx.AsyncClient | None = None
    _bucket: TokenBucket | None = None

    async def _http_open(self: Any) -> None:
        self._client = self.runtime.make_http_client(float(self.config.timeout_seconds))
        rps = getattr(self.config, "rate_limit_per_second", None)
        self._bucket = TokenBucket(rps) if rps else None

    async def _http_close(self: Any) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _url(self: Any, path: str) -> str:
        return self.config.base_url.rstrip("/") + "/" + path.lstrip("/")

    async def request(self: Any, method: str, path: str, *, params: dict[str, Any] | None = None,
                      json: Any = None, headers: dict[str, str] | None = None,
                      allow_404: bool = False) -> httpx.Response | None:
        if not isinstance(self, Connector):
            raise TypeError("HttpConnectorMixin must be mixed into a Connector")
        if self._client is None:
            await self._http_open()
        if self._bucket:
            await self._bucket.acquire()
        url = self._url(path)
        for auth_attempt in range(2):
            hdrs = {"Accept": "application/json", **(getattr(self.config, "static_headers", None) or {}),
                    **(headers or {})}
            prm = dict(params or {})
            await self.runtime.auth.apply(hdrs, prm)
            try:
                resp = await guarded_request(self._client, method, url, self.runtime.url_policy,
                                             params=prm, json=json, headers=hdrs)
            except IntegrationError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise classify_exception(exc) from None
            self.runtime.metrics.increment("connector_http_requests_total", connector=self.spec.type,
                                           status=str(resp.status_code))
            if resp.status_code == 401 and auth_attempt == 0 and await self.runtime.auth.refresh():
                await self.emit(LifecycleEventType.AUTH_REFRESHED)
                continue
            break
        if resp.status_code == 404 and allow_404:
            return None
        if resp.status_code < 400:
            return resp
        detail = _safe_error_detail(resp)
        suffix = f": {detail}" if detail else ""
        if resp.status_code == 429:
            ra = parse_retry_after(resp.headers.get("Retry-After"))
            await self.emit(LifecycleEventType.RATE_LIMITED, retry_after=ra, path=path)
            self.runtime.metrics.increment("connector_rate_limited_total", connector=self.spec.type)
            raise RateLimitedError(f"Rate limited by remote system (HTTP 429){suffix}", retry_after=ra)
        if resp.status_code in (401, 403):
            cat = ErrorCategory.AUTHENTICATION if resp.status_code == 401 else ErrorCategory.AUTHORIZATION
            raise AuthenticationError(f"Remote system rejected credentials (HTTP {resp.status_code})", category=cat)
        if resp.status_code in (408, 425) or resp.status_code >= 500:
            raise TransientError(f"Remote system error (HTTP {resp.status_code}){suffix}",
                                 details={"status": resp.status_code})
        raise PermanentError(f"Remote system rejected the request (HTTP {resp.status_code}){suffix}",
                             details={"status": resp.status_code})
