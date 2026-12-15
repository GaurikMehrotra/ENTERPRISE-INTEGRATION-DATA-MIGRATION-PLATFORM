import asyncio

import httpx
import pytest
from integration_core import SecurityViolation
from integration_core.security import (
    ApiKeyAuth,
    ApiKeyCredential,
    BasicAuth,
    BasicCredential,
    CredentialRef,
    FernetEncryptionProvider,
    OAuth2Auth,
    OAuth2ClientCredentials,
    OAuth2RefreshToken,
    UrlPolicy,
    build_guarded_client,
    credential_fingerprint,
    dump_credential_secret,
    guarded_request,
    parse_credential,
    redact,
    redact_text,
    validate_url,
)
from integration_core.security.url_policy import check_addresses


# ------------------------------------------------------------------ encryption
def test_encryption_round_trip_and_associated_data_binding():
    enc = FernetEncryptionProvider([FernetEncryptionProvider.generate_key()])
    blob = enc.encrypt(b"secret", associated_data=b"org-a:cred-1")
    assert b"secret" not in blob
    assert enc.decrypt(blob, associated_data=b"org-a:cred-1") == b"secret"
    with pytest.raises(Exception):
        enc.decrypt(blob, associated_data=b"org-b:cred-1")   # copied to another tenant → fails


def test_key_rotation_old_ciphertexts_still_decrypt():
    old, new = FernetEncryptionProvider.generate_key(), FernetEncryptionProvider.generate_key()
    blob = FernetEncryptionProvider([old]).encrypt(b"x", associated_data=b"ad")
    rotated = FernetEncryptionProvider([new, old])
    assert rotated.decrypt(blob, associated_data=b"ad") == b"x"
    assert rotated.key_id != FernetEncryptionProvider([old]).key_id


# ------------------------------------------------------------------ credentials & redaction
def test_secrets_never_appear_in_repr_or_default_dump():
    c = OAuth2ClientCredentials(token_url="https://x/token", client_id="id", client_secret="topsecret")
    assert "topsecret" not in repr(c) and "topsecret" not in c.model_dump_json()
    assert dump_credential_secret(c)["client_secret"] == "topsecret"           # only for encryption at rest
    assert parse_credential(dump_credential_secret(c)).client_secret.get_secret_value() == "topsecret"
    assert "topsecret" not in credential_fingerprint(c)


def test_redaction_of_keys_and_inline_secrets():
    out = redact({"password": "p", "nested": {"api_key": "k", "ok": 1}, "list": [{"token": "t"}]})
    assert out["password"] != "p" and out["nested"]["api_key"] != "k" and out["nested"]["ok"] == 1
    assert out["list"][0]["token"] != "t"
    assert "abc.def.ghi" not in redact_text("Authorization: Bearer abc.def.ghi")


# ------------------------------------------------------------------ URL policy / SSRF
@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x.com", "http://user:pw@x.com/", "http://", "gopher://x"])
def test_static_url_rejections(url):
    with pytest.raises(SecurityViolation):
        validate_url(url, UrlPolicy())


@pytest.mark.parametrize("addr", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "172.16.0.1", "::1", "0.0.0.0",
                                  "fe80::1", "::ffff:127.0.0.1", "169.254.169.254"])
def test_private_and_metadata_addresses_blocked(addr):
    with pytest.raises(SecurityViolation):
        check_addresses("example.com", 443, [addr], UrlPolicy())


def test_public_address_allowed():
    check_addresses("example.com", 443, ["93.184.216.34"], UrlPolicy())


def test_dev_allowlist_is_exact_host_and_port_and_never_metadata():
    p = UrlPolicy.with_dev_hosts(["localhost:8100"])
    check_addresses("localhost", 8100, ["127.0.0.1"], p)
    with pytest.raises(SecurityViolation):
        check_addresses("localhost", 8101, ["127.0.0.1"], p)      # other port
    with pytest.raises(SecurityViolation):
        check_addresses("localhost", 8100, ["169.254.169.254"], p)  # metadata never
    with pytest.raises(ValueError):
        UrlPolicy.with_dev_hosts(["localhost"])                    # must be host:port


def test_guarded_client_blocks_connect_to_loopback():
    async def go():
        async with build_guarded_client(UrlPolicy(), timeout=2) as c:
            await guarded_request(c, "GET", "http://127.0.0.1:9/", UrlPolicy())
    with pytest.raises(SecurityViolation):
        asyncio.run(go())


def _redirecting_client(location, seen):
    def handler(req: httpx.Request):
        seen.append(req)
        if req.url.host == "api.example.com":
            return httpx.Response(302, headers={"location": location})
        return httpx.Response(200)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_redirect_to_disallowed_scheme_is_blocked():
    async def go():
        async with _redirecting_client("file:///etc/passwd", []) as c:
            await guarded_request(c, "GET", "https://api.example.com/x", UrlPolicy())
    with pytest.raises(SecurityViolation):
        asyncio.run(go())


def test_cross_origin_redirect_does_not_forward_credentials():
    seen = []

    async def go():
        async with _redirecting_client("https://other.example.org/y", seen) as c:
            return await guarded_request(c, "GET", "https://api.example.com/x", UrlPolicy(),
                                         headers={"Authorization": "Bearer t"})
    assert asyncio.run(go()).status_code == 200
    assert seen[0].headers["authorization"] == "Bearer t"
    assert seen[1].url.host == "other.example.org" and "authorization" not in seen[1].headers


def test_redirect_loop_is_bounded():
    async def go():
        async with _redirecting_client("https://api.example.com/again", []) as c:
            await guarded_request(c, "GET", "https://api.example.com/x", UrlPolicy())
    with pytest.raises(SecurityViolation):
        asyncio.run(go())


# ------------------------------------------------------------------ auth providers
def test_api_key_and_basic_auth_apply():
    h, p = {}, {}
    asyncio.run(ApiKeyAuth(ApiKeyCredential(api_key="k", header_name="X-Key", prefix="Token ")).apply(h, p))
    assert h == {"X-Key": "Token k"}
    h, p = {}, {}
    asyncio.run(ApiKeyAuth(ApiKeyCredential(api_key="k", placement="query", query_param="key")).apply(h, p))
    assert p == {"key": "k"} and not h
    h = {}
    asyncio.run(BasicAuth(BasicCredential(username="u", password="p")).apply(h, {}))
    assert h["Authorization"].startswith("Basic ")


def test_oauth2_client_credentials_caches_and_refreshes():
    calls = []

    def handler(req: httpx.Request):
        calls.append(dict(httpx.QueryParams(req.content.decode())))
        return httpx.Response(200, json={"access_token": f"tok{len(calls)}", "expires_in": 3600})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            auth = OAuth2Auth(OAuth2ClientCredentials(token_url="https://login.example.com/token", client_id="cid",
                                                      client_secret="cs", scope="read"), client=c, policy=UrlPolicy())
            h1, h2 = {}, {}
            await auth.apply(h1, {})
            await auth.apply(h2, {})
            assert h1 == h2 == {"Authorization": "Bearer tok1"}
            assert await auth.refresh() is True
            h3 = {}
            await auth.apply(h3, {})
            return h3
    assert asyncio.run(go()) == {"Authorization": "Bearer tok2"}
    assert calls[0]["grant_type"] == "client_credentials" and calls[0]["scope"] == "read"


def test_oauth2_refresh_token_rotation_is_persisted_via_callback():
    rotated = []

    def handler(req):
        return httpx.Response(200, json={"access_token": "a", "expires_in": 60, "refresh_token": "new-rt"})

    async def on_rotate(ref, secret):
        rotated.append((ref.credential_id, secret.refresh_token.get_secret_value()))

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            auth = OAuth2Auth(OAuth2RefreshToken(token_url="https://login.example.com/t", client_id="c",
                                                 refresh_token="old-rt"), client=c, policy=UrlPolicy(),
                              ref=CredentialRef(credential_id="cr1", tenant_id="t", kind="oauth2_refresh_token"),
                              on_rotate=on_rotate)
            await auth.apply({}, {})
    asyncio.run(go())
    assert rotated == [("cr1", "new-rt")]


def test_oauth2_token_failure_is_safe_and_classified():
    def handler(req):
        return httpx.Response(401, json={"error": "invalid_client", "client_secret": "cs"})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            auth = OAuth2Auth(OAuth2ClientCredentials(token_url="https://login.example.com/t", client_id="c",
                                                      client_secret="cs"), client=c, policy=UrlPolicy())
            await auth.apply({}, {})
    with pytest.raises(Exception) as ei:
        asyncio.run(go())
    assert "cs" not in getattr(ei.value, "safe_message", str(ei.value)).split()


def test_oauth2_token_url_is_ssrf_checked():
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))) as c:
            auth = OAuth2Auth(OAuth2ClientCredentials(token_url="file:///etc/passwd", client_id="c",
                                                      client_secret="s"), client=c, policy=UrlPolicy())
            await auth.apply({}, {})
    with pytest.raises(Exception):
        asyncio.run(go())


@pytest.mark.parametrize("url", ["http://169.254.169.254/x", "http://10.0.0.1", "http://127.0.0.1:8100",
                                 "http://[::1]/", "http://localhost:5432", "http://api.localhost",
                                 "http://[::ffff:10.0.0.1]/"])
def test_validate_url_refuses_literal_private_addresses_statically(url):
    from integration_core.security.url_policy import UrlPolicy, validate_url
    with pytest.raises(SecurityViolation):
        validate_url(url, UrlPolicy())


def test_validate_url_static_check_honours_exact_dev_allowlist():
    from integration_core.security.url_policy import UrlPolicy, validate_url
    policy = UrlPolicy.with_dev_hosts(["localhost:8100", "127.0.0.1:8100"])
    assert validate_url("http://localhost:8100/crm", policy) == ("localhost", 8100)
    assert validate_url("http://127.0.0.1:8100", policy) == ("127.0.0.1", 8100)
    assert validate_url("https://example.com", policy) == ("example.com", 443)
    with pytest.raises(SecurityViolation):
        validate_url("http://localhost:8101", policy)
    with pytest.raises(SecurityViolation):
        validate_url("http://169.254.169.254:8100", UrlPolicy.with_dev_hosts(["169.254.169.254:8100"]))
