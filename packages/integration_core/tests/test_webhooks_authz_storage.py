import asyncio
import io
import json
import time

import pytest
from integration_core import (
    AccessDenied,
    MalformedRecordError,
    Principal,
    ResourceRef,
    RoleMatrixAuthorizer,
    SecurityViolation,
    require,
)
from integration_core.storage import LocalObjectStore
from integration_core.webhooks import MAX_BODY_BYTES, InMemoryReplayGuard, parse_event, sign_payload, verify_signature

BODY = json.dumps({"event_id": "e1", "entity": "customers", "occurred_at": "2026-01-01T00:00:00Z",
                   "data": {"id": "1"}}).encode()


def test_signature_round_trip():
    h = sign_payload("s3cret-s3cret-123", BODY)
    assert verify_signature("s3cret-s3cret-123", BODY, h) > 0


@pytest.mark.parametrize("mutate", [
    lambda h, b: (h, b + b" "),                       # body tampered
    lambda h, b: (h.replace("v1=", "v1=0"), b),        # signature tampered
    lambda h, b: (None, b),                            # missing
    lambda h, b: ("garbage", b),                       # malformed
])
def test_signature_rejections(mutate):
    h, b = mutate(sign_payload("s3cret-s3cret-123", BODY), BODY)
    with pytest.raises(SecurityViolation):
        verify_signature("s3cret-s3cret-123", b, h)


def test_wrong_secret_and_timestamp_tolerance():
    with pytest.raises(SecurityViolation):
        verify_signature("other-secret-0000", BODY, sign_payload("s3cret-s3cret-123", BODY))
    old = sign_payload("s3cret-s3cret-123", BODY, timestamp=int(time.time()) - 3600)
    with pytest.raises(SecurityViolation):
        verify_signature("s3cret-s3cret-123", BODY, old, tolerance_seconds=300)


def test_parse_event_and_limits():
    ev = parse_event(BODY)
    assert ev.event_id == "e1" and ev.records() == [{"id": "1"}]
    with pytest.raises(MalformedRecordError):
        parse_event(b"x" * (MAX_BODY_BYTES + 1))
    with pytest.raises(Exception):
        parse_event(b"{not json")


def test_replay_guard_dedups_per_scope():
    g = InMemoryReplayGuard()
    assert asyncio.run(g.remember("c1", "e1")) is True
    assert asyncio.run(g.remember("c1", "e1")) is False
    assert asyncio.run(g.remember("c2", "e1")) is True


MATRIX = {"viewer": {"jobs.read"}, "operator": {"jobs.*"}, "owner": {"*"}}
AZ = RoleMatrixAuthorizer(MATRIX)


def test_authorizer_matrix_and_wildcards():
    res = ResourceRef(type="job", id="j1", tenant_id="t1")
    require(AZ, Principal(id="u", tenant_id="t1", roles=["operator"]), "jobs.create", res)
    with pytest.raises(AccessDenied):
        require(AZ, Principal(id="u", tenant_id="t1", roles=["viewer"]), "jobs.create", res)


def test_cross_tenant_always_denied_even_for_owner():
    with pytest.raises(AccessDenied):
        require(AZ, Principal(id="u", tenant_id="t1", roles=["owner"]), "jobs.read",
                ResourceRef(type="job", id="j", tenant_id="t2"))


def test_object_store_tenant_isolation_and_limits(tmp_path):
    store = LocalObjectStore(str(tmp_path))
    key, size, sha = store.put("tenantA", io.BytesIO(b"a,b\n1,2\n"), suffix=".csv")
    assert key.startswith("tenantA/") and size == 8 and len(sha) == 64
    assert store.open("tenantA", key).read() == b"a,b\n1,2\n"
    with pytest.raises(SecurityViolation):
        store.open("tenantB", key)                       # other tenant
    with pytest.raises(SecurityViolation):
        store.open("tenantA", "tenantA/../../etc/passwd")  # traversal
    with pytest.raises(SecurityViolation):
        store.put("tenantA", io.BytesIO(b"x" * 2048), suffix=".csv", max_bytes=1024)
    assert list(tmp_path.rglob("*.part")) == []           # no partial files left behind
