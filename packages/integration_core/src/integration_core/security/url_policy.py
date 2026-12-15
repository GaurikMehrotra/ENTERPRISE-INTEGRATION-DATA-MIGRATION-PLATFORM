"""Outbound URL policy: SSRF and DNS-rebinding protection for connector HTTP traffic.

* Only http/https schemes; credentials in URLs are rejected.
* Every resolved address is checked; private, loopback, link-local (incl. cloud metadata
  169.254.169.254), multicast, reserved and unspecified ranges are blocked.
* DNS rebinding: :class:`GuardedNetworkBackend` resolves and validates the address *at
  connect time* and connects to the validated IP, so a second DNS answer cannot redirect
  the socket. TLS still verifies the original hostname (SNI/cert check happen separately).
* Redirects are never followed automatically; :func:`guarded_request` re-validates each hop.
* Local development exception: an explicit allow-list of exact ``host:port`` pairs (e.g. the
  simulated demo systems). There is no global "disable" switch.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx

from ..errors import SecurityViolation

_ALWAYS_BLOCKED_HOSTS = {"metadata.google.internal", "metadata", "instance-data"}


@dataclass(frozen=True)
class UrlPolicy:
    allowed_schemes: frozenset[str] = frozenset({"https", "http"})
    # Exact "host:port" pairs permitted to resolve to private/loopback addresses.
    private_allowlist: frozenset[str] = field(default_factory=frozenset)
    allowed_ports: frozenset[int] | None = None   # None = any port
    max_redirects: int = 3

    @classmethod
    def with_dev_hosts(cls, hosts: Iterable[str], **kw: Any) -> UrlPolicy:
        clean = frozenset(h.strip().lower() for h in hosts if h.strip())
        for h in clean:
            if ":" not in h:
                raise ValueError(f"Dev allow-list entries must be host:port, got {h!r}")
        return cls(private_allowlist=clean, **kw)


def _ip_is_public(ip: ipaddress._BaseAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    bad = (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
           or ip.is_reserved or ip.is_unspecified)
    if isinstance(ip, ipaddress.IPv6Address):
        bad = bad or ip.is_site_local
    return not bad


def validate_url(url: str, policy: UrlPolicy) -> tuple[str, int]:
    """Static checks (scheme, userinfo, host, port). Returns (host, port)."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in policy.allowed_schemes:
        raise SecurityViolation(f"URL scheme '{scheme}' is not allowed")
    if parts.username or parts.password:
        raise SecurityViolation("Credentials must not be embedded in URLs")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise SecurityViolation("URL has no host")
    if host in _ALWAYS_BLOCKED_HOSTS:
        raise SecurityViolation("URL host is blocked")
    port = parts.port or (443 if scheme == "https" else 80)
    if policy.allowed_ports is not None and port not in policy.allowed_ports:
        raise SecurityViolation(f"Port {port} is not allowed")
    # Literal addresses and localhost need no DNS to judge, so refuse them up front (for example when a
    # connector is saved). Hostnames are still resolved and checked at connect time.
    literal = "127.0.0.1" if host == "localhost" or host.endswith(".localhost") else host
    try:
        ipaddress.ip_address(literal)
    except ValueError:
        pass
    else:
        check_addresses(host, port, [literal], policy)
    return host, port


def _resolve(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise SecurityViolation(f"Host '{host}' could not be resolved") from None
    return sorted({i[4][0] for i in infos})


def check_addresses(host: str, port: int, addresses: list[str], policy: UrlPolicy) -> None:
    allow_private = f"{host}:{port}" in policy.private_allowlist
    for a in addresses:
        ip = ipaddress.ip_address(a.split("%")[0])
        if str(ip) == "169.254.169.254" or (isinstance(ip, ipaddress.IPv6Address) and str(ip).startswith("fd00:ec2")):
            raise SecurityViolation("Cloud metadata addresses are never allowed")
        if not _ip_is_public(ip) and not allow_private:
            raise SecurityViolation(f"Host '{host}' resolves to a non-public address")


async def resolve_and_check(url: str, policy: UrlPolicy) -> list[str]:
    host, port = validate_url(url, policy)
    addrs = await asyncio.get_running_loop().run_in_executor(None, _resolve, host, port)
    check_addresses(host, port, addrs, policy)
    return addrs


class GuardedNetworkBackend(httpcore.AsyncNetworkBackend):
    """Resolves + validates at connect time and connects to the validated IP literal."""

    def __init__(self, policy: UrlPolicy) -> None:
        self.policy = policy
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(self, host: str, port: int, timeout: float | None = None,  # noqa: ASYNC109 - httpcore interface
                          local_address: str | None = None, socket_options: Any = None) -> httpcore.AsyncNetworkStream:
        h = host.lower().rstrip(".")
        addrs = await asyncio.get_running_loop().run_in_executor(None, _resolve, h, port)
        check_addresses(h, port, addrs, self.policy)
        return await self._inner.connect_tcp(addrs[0], port, timeout=timeout, local_address=local_address,
                                             socket_options=socket_options)

    async def connect_unix_socket(self, *a: Any, **kw: Any) -> httpcore.AsyncNetworkStream:  # pragma: no cover
        raise SecurityViolation("Unix sockets are not allowed")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def build_guarded_client(policy: UrlPolicy, *, timeout: float = 15.0, **kwargs: Any) -> httpx.AsyncClient:
    """httpx client whose every TCP connection is SSRF-checked. Never follows redirects
    itself and ignores proxy environment variables (proxies must be configured explicitly)."""
    transport = httpx.AsyncHTTPTransport(retries=0)
    # httpx does not expose network_backend publicly; swap the pool for one using our backend.
    transport._pool = httpcore.AsyncConnectionPool(
        ssl_context=httpx.create_ssl_context(), network_backend=GuardedNetworkBackend(policy),
        max_connections=20, max_keepalive_connections=10,
    )
    return httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=False,
                             trust_env=False, **kwargs)


async def guarded_request(client: httpx.AsyncClient, method: str, url: str, policy: UrlPolicy,
                          **kwargs: Any) -> httpx.Response:
    """Send a request, validating the URL and each redirect hop against the policy."""
    validate_url(url, policy)
    for _ in range(policy.max_redirects + 1):
        resp = await client.request(method, url, **kwargs)
        if resp.is_redirect and resp.headers.get("location"):
            nxt = urljoin(url, resp.headers["location"])
            validate_url(nxt, policy)
            if urlsplit(nxt).netloc != urlsplit(url).netloc:
                # Do not forward auth headers to a different origin.
                kwargs = {k: v for k, v in kwargs.items() if k != "headers"}
            url = nxt
            if resp.status_code in (301, 302, 303):
                method, kwargs = "GET", {k: v for k, v in kwargs.items() if k not in ("json", "content", "data")}
            continue
        return resp
    raise SecurityViolation("Too many redirects")
