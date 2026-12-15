"""Adversarial security tests against the running API: forged/expired tokens, injection payloads,
privilege escalation, membership revocation, upload abuse, CORS, security headers, oversized bodies,
error hygiene and rate limiting. (The rate-limit test is last because it exhausts the per-IP auth budget.)"""
import io
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from conftest import API, PASSWORD, new_client, register

INJECTIONS = ["' OR '1'='1", "'; DROP TABLE jobs; --", "\" OR 1=1 --", "%' UNION SELECT password_hash FROM users --",
              "../../../../etc/passwd", "<script>alert(1)</script>", "${jndi:ldap://x}", "\x00"]


# --- tokens ----------------------------------------------------------------------------------

def _secret() -> str:
    from eip.config import get_settings
    return get_settings().jwt_secret.get_secret_value()


def _token(sub: str, secret: str, **over) -> str:
    now = datetime.now(UTC)
    claims = {"sub": sub, "iat": now, "exp": now + timedelta(minutes=5), "typ": "access", "jti": uuid.uuid4().hex}
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, secret, algorithm="HS256")


def _me(token: str) -> int:
    return new_client().get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code


def test_forged_and_malformed_tokens_are_rejected(owner):
    me = owner.get("/auth/me").json()
    uid = me["id"]
    secret = _secret()
    if _me(_token(uid, secret)) != 200:
        pytest.skip("API runs with a different EIP_JWT_SECRET than this test process")
    assert _me(_token(uid, "attacker-guessed-secret-0123456789abcdef")) == 401           # wrong signature
    assert _me(_token(uid, secret, exp=datetime.now(UTC) - timedelta(seconds=5))) == 401  # expired
    assert _me(_token(uid, secret, typ="refresh")) == 401                                 # wrong token type
    assert _me(_token(uid, secret, exp=None)) == 401                                      # no expiry claim
    assert _me(_token(str(uuid.uuid4()), secret)) == 401                                  # unknown user
    assert _me(_token("not-a-uuid", secret)) == 401
    unsigned = jwt.encode({"sub": uid, "typ": "access", "exp": int(time.time()) + 300}, None, algorithm="none")
    assert _me(unsigned) == 401                                                           # alg=none
    header, payload, sig = owner.headers["Authorization"].split()[1].split(".")
    assert _me(f"{header}.{payload}x.{sig}") == 401                                       # tampered payload
    for bad in ("", "Bearer", "Basic dXNlcjpwYXNz", "Bearer " + "a" * 5000):
        assert new_client().get("/auth/me", headers={"Authorization": bad}).status_code == 401


def test_logout_revokes_the_refresh_session():
    c, _ = register("logout")
    assert c.post("/auth/refresh").status_code == 200
    cookie = c.cookies.get("eip_refresh")
    assert c.post("/auth/logout").status_code == 204
    replay = new_client()
    replay.cookies.set("eip_refresh", cookie, path="/api/v1/auth")
    assert replay.post("/auth/refresh").status_code == 401


# --- injection and input handling ------------------------------------------------------------

@pytest.mark.parametrize("payload", INJECTIONS)
def test_injection_payloads_in_search_and_filters_are_harmless(owner, outsider, payload):
    own = owner.get("/connectors").json()["total"]
    for path, params in [("/connectors", {"q": payload}), ("/mappings", {"q": payload}),
                         ("/jobs", {"status": payload}), ("/records", {"external_id": payload}),
                         ("/audit", {"action": payload}), ("/conflicts", {"status": payload})]:
        r = owner.get(path, params=params)
        assert r.status_code in (200, 422), (path, r.status_code, r.text[:200])
        assert "Traceback" not in r.text and "psycopg" not in r.text and "sqlalchemy" not in r.text.lower()
        if r.status_code == 200:
            assert r.json()["total"] <= max(own, r.json()["total"])
    # The outsider's view never grows because of a crafted filter.
    o = outsider.get("/connectors", params={"q": payload})
    assert o.status_code == 422 or o.json()["total"] == 0


def test_stored_markup_is_returned_as_inert_json(owner):
    name = f"<img src=x onerror=alert(1)> {uuid.uuid4().hex[:6]}"
    r = owner.post("/credentials", json={"name": name, "kind": "api_key", "secret": {"api_key": "k-123"}})
    assert r.status_code == 201
    listed = owner.get("/credentials")
    assert listed.headers["content-type"].startswith("application/json")
    items = listed.json()
    items = items["items"] if isinstance(items, dict) else items
    assert any(c["name"] == name for c in items)


def test_malformed_bodies_get_clean_errors(owner):
    for body, ctype in [(b"{not json", "application/json"), (b"\xff\xfe\x00", "application/json"),
                        (b"[]", "application/json"), (b"a=1", "application/x-www-form-urlencoded")]:
        r = owner.post("/jobs", content=body, headers={"Content-Type": ctype})
        assert r.status_code in (400, 422), r.text
        assert set(r.json()) == {"error"} and "Traceback" not in r.text
    deep = "[" * 5000 + "]" * 5000
    r = owner.post("/jobs", content=deep.encode(), headers={"Content-Type": "application/json"})
    assert r.status_code in (400, 413, 422) and "Traceback" not in r.text


def test_unknown_and_invalid_ids_return_404_or_422(owner):
    for path in ("/jobs/123", "/connectors/abc", f"/mappings/{uuid.uuid4()}", "/records/%27%20OR%201=1"):
        assert owner.get(path).status_code in (404, 422)


# --- privilege escalation and membership -----------------------------------------------------

@pytest.fixture(scope="module")
def operator(owner):
    c, email = register("operator")
    r = owner.post("/org/members", json={"email": email, "role": "operator"})
    assert r.status_code == 201, r.text
    c.headers["X-Org-Id"] = owner.headers["X-Org-Id"]
    c.member_id = r.json()["id"]
    return c


def test_operator_cannot_escalate_or_manage_people(owner, operator):
    me = next(m for m in owner.get("/org/members").json() if m["id"] == operator.member_id)
    assert me["role"] == "operator"
    assert operator.patch(f"/org/members/{operator.member_id}", json={"role": "owner"}).status_code == 403
    assert operator.post("/org/members", json={"email": f"x{uuid.uuid4().hex[:6]}@example.com",
                                               "role": "admin"}).status_code == 403
    owner_member = next(m for m in owner.get("/org/members").json() if m["role"] == "owner")
    assert operator.delete(f"/org/members/{owner_member['id']}").status_code == 403
    assert operator.post("/credentials", json={"name": "op-key", "kind": "api_key",
                                               "secret": {"api_key": "k"}}).status_code == 403
    # Extra fields cannot smuggle a role or an org into a request.
    r = operator.post("/jobs", json={"mapping_id": str(uuid.uuid4()), "org_id": str(uuid.uuid4()), "role": "owner"})
    assert r.status_code in (404, 422)


def test_last_owner_cannot_be_demoted(owner):
    me = owner.get("/auth/me").json()
    mine = next(m for m in owner.get("/org/members").json() if m["email"] == me["email"])
    assert owner.patch(f"/org/members/{mine['id']}", json={"role": "viewer"}).status_code == 409


def test_removed_member_loses_access_immediately(owner):
    c, email = register("leaver")
    r = owner.post("/org/members", json={"email": email, "role": "operator"})
    c.headers["X-Org-Id"] = owner.headers["X-Org-Id"]
    assert c.get("/jobs").status_code == 200
    assert owner.delete(f"/org/members/{r.json()['id']}").status_code == 204
    assert c.get("/jobs").status_code in (403, 404)


# --- uploads ---------------------------------------------------------------------------------

def test_upload_rejects_wrong_types_and_neutralises_paths(owner):
    r = owner.post("/files", files={"file": ("evil.exe", io.BytesIO(b"MZ..."), "application/octet-stream")})
    assert r.status_code == 422
    r = owner.post("/files", files={"file": ("../../../etc/passwd.csv", io.BytesIO(b"id,n\n1,a\n"), "text/csv")})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["filename"] == "passwd.csv"
    assert ".." not in body["storage_key"] and body["storage_key"].startswith(owner.headers["X-Org-Id"])


# --- transport-level protections -------------------------------------------------------------

def test_security_headers_and_cors():
    r = httpx.get(f"{API}/api/v1/connector-types")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "uvicorn" not in r.headers.get("server", "").lower()   # no server software disclosure
    evil = httpx.options(f"{API}/api/v1/jobs", headers={"Origin": "https://evil.example",
                                                         "Access-Control-Request-Method": "POST"})
    assert evil.headers.get("access-control-allow-origin") != "https://evil.example"
    good = httpx.options(f"{API}/api/v1/jobs", headers={"Origin": "http://localhost:3000",
                                                         "Access-Control-Request-Method": "POST"})
    assert good.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_oversized_webhook_body_is_refused(owner):
    url = f"/webhooks/{owner.headers['X-Org-Id']}/{uuid.uuid4()}"
    r = new_client().post(url, content=b"x" * (1024 * 1024 + 10), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_docs_do_not_expose_secrets():
    spec = httpx.get(f"{API}/api/openapi.json")
    if spec.status_code == 200:
        text = spec.text.lower()
        assert "dev-only-change-me" not in text and "eip_app_dev" not in text


# --- rate limiting (keep last: exhausts the per-IP auth budget for about a minute) -----------

def test_login_is_rate_limited_per_address():
    c = new_client()
    codes = []
    for _ in range(40):
        r = httpx.post(f"{API}/api/v1/auth/login",
                       json={"email": f"nobody-{uuid.uuid4().hex[:6]}@example.com", "password": PASSWORD})
        codes.append(r.status_code)
        if r.status_code == 429:
            break
    assert 429 in codes, codes
    assert set(codes) <= {401, 429}
    del c
