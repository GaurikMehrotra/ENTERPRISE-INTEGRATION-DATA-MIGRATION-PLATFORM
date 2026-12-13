"""End-to-end API behaviour against the running stack: auth, RBAC, tenant isolation, secrets, SSRF,
webhooks and the full demo migration flow (quarantine → DLQ → replay → idempotent rerun → reconciliation)."""
import json
import time
import uuid

import pytest
from conftest import PASSWORD, new_client, register

from integration_core.webhooks import sign_payload


# --- auth ----------------------------------------------------------------------------------

def test_register_rejects_weak_password_and_duplicate_email(owner):
    c = new_client()
    r = c.post("/auth/register", json={"email": f"weak-{uuid.uuid4().hex[:8]}@example.com",
                                       "password": "short", "full_name": "W"})
    assert r.status_code == 422 and "Password must contain" in r.json()["error"]["message"]
    r = c.post("/auth/register", json={"email": owner.email.upper(), "password": PASSWORD, "full_name": "Dup"})
    assert r.status_code == 409


def test_requests_without_token_are_rejected():
    c = new_client()
    assert c.get("/jobs").status_code == 401
    c.headers["Authorization"] = "Bearer not-a-jwt"
    assert c.get("/auth/me").status_code == 401


def test_refresh_token_rotation_and_reuse_detection():
    c, email = register("rotator")
    first = c.cookies.get("eip_refresh")
    assert first
    r = c.post("/auth/refresh")
    assert r.status_code == 200 and c.cookies.get("eip_refresh") != first
    # Replaying the already-rotated token revokes the whole family.
    thief = new_client()
    thief.cookies.set("eip_refresh", first, path="/api/v1/auth")
    assert thief.post("/auth/refresh").status_code == 401
    assert c.post("/auth/refresh").status_code == 401


def test_account_locks_after_repeated_failures():
    _, email = register("locked")
    c = new_client()
    codes = [c.post("/auth/login", json={"email": email, "password": "Wrong-pass-123"}).status_code for _ in range(5)]
    assert codes == [401] * 5
    r = c.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 423   # even the right password is refused while locked
    # Unknown users get the same generic answer as wrong passwords.
    r = c.post("/auth/login", json={"email": f"nobody-{uuid.uuid4().hex[:6]}@example.com", "password": PASSWORD})
    assert r.status_code == 401 and r.json()["error"]["message"] == "Invalid email or password"


# --- RBAC and tenant isolation -------------------------------------------------------------

def test_viewer_can_read_but_not_change(owner, mappings):
    viewer, email = register("viewer")
    r = owner.post("/org/members", json={"email": email, "role": "viewer"})
    assert r.status_code == 201, r.text
    viewer.headers["X-Org-Id"] = owner.headers["X-Org-Id"]
    assert viewer.get("/jobs").status_code == 200
    mid = mappings["[DEMO] CSV customers → CRM"]["id"]
    assert viewer.post("/jobs", json={"mapping_id": mid}).status_code == 403
    assert viewer.post("/credentials", json={"name": "x-key", "kind": "api_key",
                                             "secret": {"api_key": "k"}}).status_code == 403
    assert viewer.post("/org/members", json={"email": email, "role": "owner"}).status_code == 403


def test_other_tenant_cannot_see_or_touch_anything(owner, outsider, mappings, csv_job):
    mp = mappings["[DEMO] CSV customers → CRM"]
    jid = csv_job["id"]
    dl = owner.get("/dead-letters", params={"job_id": jid}).json()["items"]
    q = owner.get("/quarantine", params={"job_id": jid}).json()["items"]
    assert outsider.get(f"/jobs/{jid}").status_code == 404
    assert outsider.get(f"/mappings/{mp['id']}").status_code == 404
    assert outsider.get(f"/connectors/{mp['source_connector_id']}").status_code == 404
    assert outsider.get(f"/records/{q[0]['record_result_id']}").status_code == 404
    assert outsider.get("/quarantine", params={"job_id": jid}).json()["items"] == []
    assert outsider.post(f"/jobs/{jid}/rerun").status_code == 404
    if dl:
        assert outsider.post("/dead-letters/replay", json={"ids": [d["id"] for d in dl]}).status_code in (404, 422)
    rep = owner.get("/reconciliation", params={"job_id": jid}).json()["items"]
    if rep:
        assert outsider.get(f"/reconciliation/{rep[0]['id']}/export").status_code == 404
    # Pointing X-Org-Id at a tenant you do not belong to is refused.
    spoof = new_client()
    spoof.headers.update({"Authorization": outsider.headers["Authorization"], "X-Org-Id": owner.headers["X-Org-Id"]})
    assert spoof.get("/jobs").status_code in (403, 404)


# --- secrets and SSRF ----------------------------------------------------------------------

def test_credentials_are_never_returned(owner):
    secret = f"sk-test-{uuid.uuid4().hex}"
    r = owner.post("/credentials", json={"name": f"key-{secret[-6:]}", "kind": "api_key",
                                         "secret": {"api_key": secret, "header_name": "X-Api-Key"}})
    assert r.status_code == 201, r.text
    assert secret not in r.text
    assert secret not in owner.get("/credentials").text
    assert secret not in owner.get("/audit", params={"page_size": 100}).text


@pytest.mark.parametrize("url", ["http://169.254.169.254/latest", "http://10.1.2.3", "http://localhost:5432",
                                 "file:///etc/passwd", "http://user:pw@example.com"])
def test_connector_urls_are_ssrf_checked(owner, url):
    r = owner.post("/connectors", json={"name": f"bad-{uuid.uuid4().hex[:6]}", "connector_type": "rest_api_source",
                                        "config": {"base_url": url, "endpoints": [{"entity": "x", "path": "/x"}]}})
    assert r.status_code == 422, r.text
    assert "security policy" in r.json()["error"]["message"]


def test_errors_do_not_leak_internals(owner):
    r = owner.get(f"/jobs/{uuid.uuid4()}")
    assert r.status_code == 404 and set(r.json()) == {"error"}
    r = owner.post("/jobs", json={"mapping_id": "not-a-uuid"})
    assert r.status_code == 422 and "Traceback" not in r.text


# --- webhooks ------------------------------------------------------------------------------

def test_webhook_signature_and_dedup(owner):
    secret = uuid.uuid4().hex
    cred = owner.post("/credentials", json={"name": f"wh-{secret[:6]}", "kind": "hmac_secret",
                                            "secret": {"secret": secret}})
    assert cred.status_code == 201, cred.text
    conn = owner.post("/connectors", json={"name": f"hook-{secret[:6]}", "connector_type": "webhook",
                                           "config": {"entity": "customers"}, "credential_id": cred.json()["id"]})
    assert conn.status_code == 201, conn.text
    org, cid = owner.headers["X-Org-Id"], conn.json()["id"]
    body = json.dumps({"event_id": f"evt-{secret[:8]}", "entity": "customers",
                       "occurred_at": "2024-05-01T00:00:00Z", "data": {"id": "W1", "name": "Hook"}}).encode()
    anon = new_client()
    url = f"/webhooks/{org}/{cid}"
    h = {"Content-Type": "application/json"}

    assert anon.post(url, content=body, headers=h).status_code == 401                         # unsigned
    bad = sign_payload("wrong-secret", body)
    assert anon.post(url, content=body, headers={**h, "X-EIP-Signature": bad}).status_code == 401
    old = sign_payload(secret, body, timestamp=int(time.time()) - 3600)
    assert anon.post(url, content=body, headers={**h, "X-EIP-Signature": old}).status_code == 401  # stale
    tampered = sign_payload(secret, body)
    assert anon.post(url, content=body + b" ", headers={**h, "X-EIP-Signature": tampered}).status_code == 401
    # Unknown connector looks exactly like a bad signature (no enumeration).
    assert anon.post(f"/webhooks/{org}/{uuid.uuid4()}", content=body,
                     headers={**h, "X-EIP-Signature": sign_payload(secret, body)}).status_code == 401

    ok = anon.post(url, content=body, headers={**h, "X-EIP-Signature": sign_payload(secret, body)})
    assert ok.status_code == 202 and ok.json()["status"] != "duplicate"
    again = anon.post(url, content=body, headers={**h, "X-EIP-Signature": sign_payload(secret, body)})
    assert again.status_code == 202 and again.json()["status"] == "duplicate"


# --- the full migration flow -------------------------------------------------------------

def test_csv_migration_quarantines_bad_rows_and_dead_letters_outage(owner, csv_job):
    s = csv_job["stats"]
    assert csv_job["status"] == "partially_completed"
    assert s["quarantined"] > 0 and s["dead_lettered"] > 0 and s["created"] > 0
    q = owner.get("/quarantine", params={"job_id": csv_job["id"]}).json()["items"]
    assert len(q) == s["quarantined"] and all(x["reason"] for x in q)
    dl = owner.get("/dead-letters", params={"job_id": csv_job["id"]}).json()["items"]
    assert len(dl) == s["dead_lettered"] and all(d["replay_eligible"] for d in dl)
    assert all("Traceback" not in json.dumps(d) for d in dl)


def test_replay_then_rerun_creates_no_duplicates_and_reconciles(owner, mappings, csv_job):
    dl = owner.get("/dead-letters", params={"job_id": csv_job["id"]}).json()["items"]
    r = owner.post("/dead-letters/replay", json={"ids": [d["id"] for d in dl]})
    assert r.status_code == 201, r.text
    for jid in r.json()["jobs"]:
        j = owner.wait_job(jid)
        assert j["status"] == "completed" and j["stats"]["created"] == len(dl)
    target = next(c for c in owner.get("/connectors").json()["items"]
                  if c["id"] == mappings["[DEMO] CSV customers → CRM"]["target_connector_id"])
    before = owner.get(f"/connectors/{target['id']}/target-records", params={"entity": "customers"}).json()

    rr = owner.post(f"/jobs/{csv_job['id']}/rerun")
    assert rr.status_code == 201
    j = owner.wait_job(rr.json()["id"])
    assert j["stats"]["created"] == 0 and j["stats"]["dead_lettered"] == 0
    after = owner.get(f"/connectors/{target['id']}/target-records", params={"entity": "customers"}).json()
    assert len(after) == len(before)
    keys = [x["key"] for x in after]
    assert len(keys) == len(set(keys))

    rep = owner.get("/reconciliation", params={"job_id": j["id"]}).json()["items"]
    assert rep and rep[0]["balanced"] is True
    export = owner.get(f"/reconciliation/{rep[0]['id']}/export")
    assert export.status_code == 200


@pytest.mark.parametrize("name", ["[DEMO] Legacy ERP → CRM", "[DEMO] Contacts API → CRM"])
def test_incremental_sources_read_nothing_new_on_second_run(owner, mappings, name):
    first = owner.run_job(mappings[name]["id"], mode="incremental")
    assert first["status"] in ("completed", "partially_completed"), first
    second = owner.run_job(mappings[name]["id"], mode="incremental")
    assert second["status"] == "completed"
    assert second["stats"]["created"] == 0 and second["stats"].get("read", 0) == 0


def test_audit_log_records_actions_and_is_read_only(owner):
    items = owner.get("/audit", params={"page_size": 200}).json()["items"]
    actions = {a["action"] for a in items}
    assert {"connector.created", "credential.created"} & actions
    a = items[0]
    assert owner.delete(f"/audit/{a['id']}").status_code in (404, 405)
    assert owner.patch(f"/audit/{a['id']}", json={}).status_code in (404, 405)


def test_health_and_metrics_endpoints():
    import httpx

    from conftest import API
    assert httpx.get(f"{API}/healthz").status_code == 200
    assert httpx.get(f"{API}/readyz").json()["status"] == "ready"
    m = httpx.get(f"{API}/metrics")
    assert m.status_code == 200 and "eip_" in m.text
