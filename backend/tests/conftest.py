"""API integration tests run against a live stack (API + worker + Postgres + Redis + demo systems).

Start the stack first (see README "Testing"); the whole module is skipped when the API is not reachable.
Override the address with EIP_TEST_API (default http://127.0.0.1:8000).
"""
import os
import time
import uuid

import httpx
import pytest

API = os.environ.get("EIP_TEST_API", "http://127.0.0.1:8000")
PASSWORD = "Sup3rSecret!x"
TERMINAL = {"completed", "partially_completed", "failed", "cancelled"}


def _ready() -> bool:
    try:
        return httpx.get(f"{API}/readyz", timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


def pytest_collection_modifyitems(config, items):
    if not _ready():
        skip = pytest.mark.skip(reason=f"API stack not reachable at {API}")
        for it in items:
            it.add_marker(skip)


class Client(httpx.Client):
    """httpx client that waits out the per-IP auth rate limit instead of failing the test run."""

    def request(self, method, url, **kw):
        for _ in range(3):
            r = super().request(method, url, **kw)
            if r.status_code == 429 and "/auth/" in str(url):
                time.sleep(int(r.headers.get("Retry-After", "30")))
                continue
            return r
        return r

    def wait_job(self, job_id: str, timeout: float = 180) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            j = self.get(f"/jobs/{job_id}").json()
            if j["status"] in TERMINAL:
                return j
            time.sleep(0.5)
        raise AssertionError(f"job {job_id} did not finish: {j['status']}")

    def run_job(self, mapping_id: str, **kw) -> dict:
        r = self.post("/jobs", json={"mapping_id": mapping_id, **kw})
        assert r.status_code == 201, r.text
        return self.wait_job(r.json()["id"])


def new_client() -> Client:
    return Client(base_url=f"{API}/api/v1", timeout=60)


def register(tag: str) -> tuple[Client, str]:
    c = new_client()
    email = f"{tag}-{uuid.uuid4().hex[:10]}@example.com"
    r = c.post("/auth/register", json={"email": email, "password": PASSWORD, "full_name": tag.title()})
    assert r.status_code == 201, r.text
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    return c, email


def with_org(c: Client, name: str, demo: bool) -> str:
    r = c.post("/orgs", json={"name": name, "load_demo": demo})
    assert r.status_code == 201, r.text
    c.headers["X-Org-Id"] = r.json()["id"]
    return r.json()["id"]


@pytest.fixture(scope="session")
def owner():
    c, email = register("owner")
    with_org(c, "Test Demo Org", demo=True)
    c.email = email
    return c


@pytest.fixture(scope="session")
def outsider():
    c, email = register("outsider")
    with_org(c, "Other Tenant", demo=False)
    c.email = email
    return c


@pytest.fixture(scope="session")
def mappings(owner):
    return {m["name"]: m for m in owner.get("/mappings").json()["items"]}


@pytest.fixture(scope="session")
def csv_job(owner, mappings):
    """One full CSV migration with the simulated outage on, shared by the flow tests."""
    owner.post("/org/demo/target", json={"flaky_outage": True, "rate_limit_every": 7}).raise_for_status()
    try:
        return owner.run_job(mappings["[DEMO] CSV customers → CRM"]["id"], batch_size=10)
    finally:
        owner.post("/org/demo/target", json={"flaky_outage": False}).raise_for_status()
