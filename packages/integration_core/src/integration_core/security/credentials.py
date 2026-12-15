"""Credential models, secure references and authentication providers.

Applications store secrets wherever they like (encrypted DB rows, a vault, ...) and
implement :class:`CredentialResolver`. Connectors only ever receive an
:class:`AuthProvider`, which knows how to decorate outgoing requests and refresh itself.
Secret values are wrapped in ``SecretStr`` so they never appear in ``repr``/``model_dump``.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, Field, SecretStr

from ..errors import AuthenticationError, ConfigurationError
from .url_policy import UrlPolicy, guarded_request


class CredentialRef(BaseModel):
    """Opaque pointer to a stored credential. Safe to keep in connector config."""

    credential_id: str
    tenant_id: str
    kind: str


class ApiKeyCredential(BaseModel):
    kind: Literal["api_key"] = "api_key"
    api_key: SecretStr
    header_name: str = Field(default="X-API-Key", pattern=r"^[A-Za-z0-9-]{1,64}$")
    prefix: str = Field(default="", max_length=20)       # e.g. "Bearer "
    placement: Literal["header", "query"] = "header"
    query_param: str = Field(default="api_key", pattern=r"^[A-Za-z0-9_]{1,64}$")


class OAuth2ClientCredentials(BaseModel):
    kind: Literal["oauth2_client_credentials"] = "oauth2_client_credentials"
    token_url: str
    client_id: str
    client_secret: SecretStr
    scope: str | None = None
    audience: str | None = None
    auth_method: Literal["client_secret_post", "client_secret_basic"] = "client_secret_post"


class OAuth2RefreshToken(BaseModel):
    """Authorization-code flow result: a long-lived refresh token (rotated on use if the
    provider issues a new one)."""

    kind: Literal["oauth2_refresh_token"] = "oauth2_refresh_token"
    token_url: str
    client_id: str
    client_secret: SecretStr | None = None
    refresh_token: SecretStr
    scope: str | None = None


class BasicCredential(BaseModel):
    kind: Literal["basic"] = "basic"
    username: str
    password: SecretStr


class HmacSecret(BaseModel):
    """Shared secret for webhook signature verification."""

    kind: Literal["hmac_secret"] = "hmac_secret"
    secret: SecretStr


CredentialSecret = Annotated[
    ApiKeyCredential | OAuth2ClientCredentials | OAuth2RefreshToken | BasicCredential | HmacSecret,
    Field(discriminator="kind"),
]


class _Envelope(BaseModel):
    secret: CredentialSecret


def parse_credential(data: dict[str, Any]) -> CredentialSecret:
    return _Envelope.model_validate({"secret": data}).secret


def dump_credential_secret(cred: BaseModel) -> dict[str, Any]:
    """Serialize *including* secret values — only for encrypting at rest."""
    out: dict[str, Any] = {}
    for k, v in cred:
        out[k] = v.get_secret_value() if isinstance(v, SecretStr) else v
    return out


def credential_fingerprint(cred: BaseModel) -> str:
    """Non-reversible hint for operators, e.g. '…a1b2'."""
    for name in ("api_key", "client_secret", "refresh_token", "password", "secret"):
        v = getattr(cred, name, None)
        if isinstance(v, SecretStr):
            s = v.get_secret_value()
            return "…" + s[-4:] if len(s) >= 8 else "…"
    return "…"


@runtime_checkable
class CredentialResolver(Protocol):
    async def resolve(self, ref: CredentialRef) -> CredentialSecret: ...


class RotationCallback(Protocol):
    async def __call__(self, ref: CredentialRef | None, new_secret: BaseModel) -> None: ...


class AuthProvider(Protocol):
    """Decorates outgoing requests. ``refresh`` is called once after a 401."""

    async def apply(self, request_headers: dict[str, str], params: dict[str, Any]) -> None: ...

    async def refresh(self) -> bool: ...


class NoAuth:
    async def apply(self, request_headers: dict[str, str], params: dict[str, Any]) -> None:
        return None

    async def refresh(self) -> bool:
        return False


class ApiKeyAuth:
    def __init__(self, cred: ApiKeyCredential) -> None:
        self.cred = cred

    async def apply(self, request_headers: dict[str, str], params: dict[str, Any]) -> None:
        key = self.cred.api_key.get_secret_value()
        if self.cred.placement == "header":
            request_headers[self.cred.header_name] = f"{self.cred.prefix}{key}"
        else:
            params[self.cred.query_param] = key

    async def refresh(self) -> bool:
        return False


class BasicAuth:
    def __init__(self, cred: BasicCredential) -> None:
        self.cred = cred

    async def apply(self, request_headers: dict[str, str], params: dict[str, Any]) -> None:
        import base64

        raw = f"{self.cred.username}:{self.cred.password.get_secret_value()}".encode()
        request_headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()

    async def refresh(self) -> bool:
        return False


class OAuth2Auth:
    """OAuth2 bearer-token provider for client-credentials and refresh-token grants.

    Tokens are cached in memory until 30s before expiry; ``refresh()`` forces a new token
    (called on 401). When a refresh-token grant returns a rotated refresh token, the
    ``on_rotate`` callback persists it (credential rotation interface).
    """

    def __init__(self, cred: OAuth2ClientCredentials | OAuth2RefreshToken, *, client: httpx.AsyncClient,
                 policy: UrlPolicy, ref: CredentialRef | None = None,
                 on_rotate: Callable[[CredentialRef | None, BaseModel], Awaitable[None]] | None = None) -> None:
        self.cred = cred
        self.client = client
        self.policy = policy
        self.ref = ref
        self.on_rotate = on_rotate
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def _fetch_token(self) -> None:
        data: dict[str, Any]
        headers: dict[str, str] = {"Accept": "application/json"}
        c = self.cred
        if isinstance(c, OAuth2ClientCredentials):
            data = {"grant_type": "client_credentials"}
            if c.scope:
                data["scope"] = c.scope
            if c.audience:
                data["audience"] = c.audience
            if c.auth_method == "client_secret_basic":
                import base64

                raw = f"{c.client_id}:{c.client_secret.get_secret_value()}".encode()
                headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
            else:
                data["client_id"] = c.client_id
                data["client_secret"] = c.client_secret.get_secret_value()
        else:
            data = {"grant_type": "refresh_token", "refresh_token": c.refresh_token.get_secret_value(),
                    "client_id": c.client_id}
            if c.client_secret:
                data["client_secret"] = c.client_secret.get_secret_value()
            if c.scope:
                data["scope"] = c.scope
        try:
            resp = await guarded_request(self.client, "POST", c.token_url, self.policy, data=data, headers=headers)
        except httpx.HTTPError:
            raise AuthenticationError("OAuth2 token endpoint unreachable", category=None) from None
        if resp.status_code >= 400:
            raise AuthenticationError(f"OAuth2 token request rejected (HTTP {resp.status_code})")
        try:
            body = resp.json()
            self._token = body["access_token"]
        except (ValueError, KeyError):
            raise ConfigurationError("OAuth2 token endpoint returned an unexpected response") from None
        self._expires_at = time.monotonic() + float(body.get("expires_in", 3600)) - 30
        new_rt = body.get("refresh_token")
        if isinstance(c, OAuth2RefreshToken) and new_rt and new_rt != c.refresh_token.get_secret_value():
            self.cred = c.model_copy(update={"refresh_token": SecretStr(new_rt)})
            if self.on_rotate:
                await self.on_rotate(self.ref, self.cred)

    async def apply(self, request_headers: dict[str, str], params: dict[str, Any]) -> None:
        async with self._lock:
            if not self._token or time.monotonic() >= self._expires_at:
                await self._fetch_token()
        request_headers["Authorization"] = f"Bearer {self._token}"

    async def refresh(self) -> bool:
        async with self._lock:
            self._token = None
            await self._fetch_token()
        return True


def build_auth_provider(secret: CredentialSecret | None, *, client: httpx.AsyncClient, policy: UrlPolicy,
                        ref: CredentialRef | None = None,
                        on_rotate: Callable[[CredentialRef | None, BaseModel], Awaitable[None]] | None = None) -> AuthProvider:
    if secret is None:
        return NoAuth()
    if isinstance(secret, ApiKeyCredential):
        return ApiKeyAuth(secret)
    if isinstance(secret, BasicCredential):
        return BasicAuth(secret)
    if isinstance(secret, (OAuth2ClientCredentials, OAuth2RefreshToken)):
        return OAuth2Auth(secret, client=client, policy=policy, ref=ref, on_rotate=on_rotate)
    raise ConfigurationError(f"Credential kind '{secret.kind}' cannot authenticate HTTP requests")
