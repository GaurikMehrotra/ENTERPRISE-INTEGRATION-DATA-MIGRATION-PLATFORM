"""Conflict handling end to end: a record changed in the target (CRM) and at the source is detected,
held for an operator decision under the `manual` policy, resolved per field, and overwritten under `source_wins`."""
import time
import uuid

import pytest

WEBHOOK_MAPPING = "[DEMO] Webhook customers → CRM"


@pytest.fixture(scope="module")
def webhook(owner, mappings):
    conn = next(c for c in owner.get("/webhook-connectors").json() if c["name"] == "[DEMO] Partner webhook")
    mapping = mappings[WEBHOOK_MAPPING]
    yield conn, mapping
    owner.patch(f"/mappings/{mapping['id']}", json={"conflict_policy": "source_wins"})


def send(owner, conn_id: str, data: dict) -> dict:
    """Send a signed event through the real ingestion path and wait for the job it starts."""
    r = owner.post(f"/webhook-connectors/{conn_id}/test-event", json={"data": data})
    assert r.status_code == 200 and r.json()["status"] == "accepted", r.text
    event_id = r.json()["event_id"]
    end = time.time() + 60
    while time.time() < end:
        events = owner.get(f"/webhook-connectors/{conn_id}/events", params={"page_size": 50}).json()["items"]
        ev = next((e for e in events if e["event_id"] == event_id), None)
        if ev and ev.get("job_id"):
            return owner.wait_job(ev["job_id"])
        time.sleep(0.5)
    raise AssertionError("webhook event was not turned into a job")


def crm_record(owner, mapping, key: str) -> dict:
    recs = owner.get(f"/connectors/{mapping['target_connector_id']}/target-records",
                     params={"entity": "customers"}).json()
    return next(r for r in recs if r["key"] == key)["data"]


def customer(uid: str, name: str, ts: str) -> dict:
    return {"id": uid, "name": name, "email": f"{uid}@example.com", "country": "us", "active": True, "updated_at": ts}


def test_manual_policy_holds_conflict_and_operator_resolves_it(owner, webhook):
    conn, mapping = webhook
    assert owner.patch(f"/mappings/{mapping['id']}", json={"conflict_policy": "manual"}).status_code == 200
    uid = f"c{uuid.uuid4().hex[:8]}"
    key = f"WH-{uid}"

    first = send(owner, conn["id"], customer(uid, "Original Name", "2024-01-01T00:00:00Z"))
    assert first["stats"]["created"] == 1, first["stats"]
    assert crm_record(owner, mapping, key)["full_name"] == "Original Name"

    # Someone edits the record in the CRM, then the source changes the same field.
    r = owner.post("/org/demo/target/edit", json={"key": key, "changes": {"full_name": "Edited In CRM"}})
    assert r.status_code == 200, r.text
    second = send(owner, conn["id"], customer(uid, "Changed At Source", "2024-02-01T00:00:00Z"))
    assert second["stats"]["conflicts"] == 1 and second["stats"]["updated"] == 0, second["stats"]
    assert crm_record(owner, mapping, key)["full_name"] == "Edited In CRM"   # nothing overwritten

    conflicts = owner.get("/conflicts", params={"job_id": second["id"]}).json()["items"]
    assert len(conflicts) == 1
    c = owner.get(f"/conflicts/{conflicts[0]['id']}").json()
    fc = {f["field"]: f for f in c["field_conflicts"]}
    assert fc["full_name"]["source_value"] == "Changed At Source"
    assert fc["full_name"]["target_value"] == "Edited In CRM"

    # Every conflicting field needs a decision.
    assert owner.post(f"/conflicts/{c['id']}/resolve", json={"choices": {}}).status_code == 422
    choices = {f: "target" for f in fc}
    r = owner.post(f"/conflicts/{c['id']}/resolve", json={"choices": choices, "note": "CRM edit is correct"})
    assert r.status_code == 200 and r.json()["status"] == "resolved", r.text
    assert crm_record(owner, mapping, key)["full_name"] == "Edited In CRM"
    assert owner.post(f"/conflicts/{c['id']}/resolve", json={"choices": choices}).status_code == 409
    actions = {a["action"] for a in owner.get("/audit", params={"page_size": 100}).json()["items"]}
    assert "conflict.resolved" in actions


def test_resolving_with_source_value_writes_it(owner, webhook):
    conn, mapping = webhook
    owner.patch(f"/mappings/{mapping['id']}", json={"conflict_policy": "manual"})
    uid = f"s{uuid.uuid4().hex[:8]}"
    key = f"WH-{uid}"
    send(owner, conn["id"], customer(uid, "Original Name", "2024-01-01T00:00:00Z"))
    owner.post("/org/demo/target/edit", json={"key": key, "changes": {"full_name": "Edited In CRM"}})
    job = send(owner, conn["id"], customer(uid, "Changed At Source", "2024-02-01T00:00:00Z"))
    c = owner.get("/conflicts", params={"job_id": job["id"]}).json()["items"][0]
    choices = {f["field"]: "source" for f in c["field_conflicts"]}
    assert owner.post(f"/conflicts/{c['id']}/resolve", json={"choices": choices}).status_code == 200
    assert crm_record(owner, mapping, key)["full_name"] == "Changed At Source"


def test_dismissed_conflict_cannot_be_resolved(owner, webhook):
    conn, mapping = webhook
    owner.patch(f"/mappings/{mapping['id']}", json={"conflict_policy": "manual"})
    uid = f"d{uuid.uuid4().hex[:8]}"
    send(owner, conn["id"], customer(uid, "Original Name", "2024-01-01T00:00:00Z"))
    owner.post("/org/demo/target/edit", json={"key": f"WH-{uid}", "changes": {"full_name": "Edited In CRM"}})
    job = send(owner, conn["id"], customer(uid, "Changed At Source", "2024-02-01T00:00:00Z"))
    c = owner.get("/conflicts", params={"job_id": job["id"]}).json()["items"][0]
    assert owner.post(f"/conflicts/{c['id']}/dismiss").status_code == 200
    assert owner.post(f"/conflicts/{c['id']}/resolve",
                      json={"choices": {f["field"]: "source" for f in c["field_conflicts"]}}).status_code == 409


def test_source_wins_policy_overwrites_target_edit(owner, webhook):
    conn, mapping = webhook
    owner.patch(f"/mappings/{mapping['id']}", json={"conflict_policy": "source_wins"})
    uid = f"w{uuid.uuid4().hex[:8]}"
    key = f"WH-{uid}"
    send(owner, conn["id"], customer(uid, "Original Name", "2024-01-01T00:00:00Z"))
    owner.post("/org/demo/target/edit", json={"key": key, "changes": {"full_name": "Edited In CRM"}})
    job = send(owner, conn["id"], customer(uid, "Changed At Source", "2024-02-01T00:00:00Z"))
    assert job["stats"]["updated"] == 1 and job["stats"]["conflicts"] == 0, job["stats"]
    assert crm_record(owner, mapping, key)["full_name"] == "Changed At Source"
    assert owner.get("/conflicts", params={"job_id": job["id"]}).json()["items"] == []


def test_other_tenant_cannot_see_or_resolve_conflicts(owner, outsider, webhook):
    conn, mapping = webhook
    owner.patch(f"/mappings/{mapping['id']}", json={"conflict_policy": "manual"})
    uid = f"t{uuid.uuid4().hex[:8]}"
    send(owner, conn["id"], customer(uid, "Original Name", "2024-01-01T00:00:00Z"))
    owner.post("/org/demo/target/edit", json={"key": f"WH-{uid}", "changes": {"full_name": "Edited In CRM"}})
    job = send(owner, conn["id"], customer(uid, "Changed At Source", "2024-02-01T00:00:00Z"))
    c = owner.get("/conflicts", params={"job_id": job["id"]}).json()["items"][0]
    assert outsider.get(f"/conflicts/{c['id']}").status_code == 404
    assert outsider.post(f"/conflicts/{c['id']}/resolve",
                         json={"choices": {f["field"]: "source" for f in c["field_conflicts"]}}).status_code == 404
    assert outsider.get("/conflicts", params={"job_id": job["id"]}).json()["items"] == []
