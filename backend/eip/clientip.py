"""The visitor's IP address, for rate limits and the audit log.

Behind the web app's server-side proxy (for example on Vercel) every request reaches the API from the proxy's
address. The proxy therefore sends the visitor's address in ``X-EIP-Client-IP`` together with the shared secret
``EIP_PROXY_SECRET``. The header is believed only when the secret matches, so callers that reach the API directly
cannot choose their own address; they are identified by the connecting address as before.
"""

from __future__ import annotations

import ipaddress
import secrets

from fastapi import Request

from .config import get_settings


def client_ip(request: Request, default: str | None = "unknown") -> str | None:
    secret = get_settings().proxy_secret
    if secret is not None and secret.get_secret_value():
        sent = request.headers.get("x-eip-proxy-secret", "")
        if sent and secrets.compare_digest(sent.encode(), secret.get_secret_value().encode()):
            claimed = request.headers.get("x-eip-client-ip", "").strip()
            try:
                return str(ipaddress.ip_address(claimed))
            except ValueError:
                pass
    return request.client.host if request.client else default
