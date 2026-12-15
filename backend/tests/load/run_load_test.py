"""Load and performance test against a running stack (API + worker + demo systems + PostgreSQL + Redis).

Four phases, each with pass/fail thresholds:
  1. Sustained API load: several users issue a steady mix of read requests within the per-user rate limit;
     reports p50/p95/p99 latency and requires zero server errors and p95 under --p95-ms.
  2. Throttling: one user bursts well above its limit; requires 429 answers and zero server errors.
  3. Bulk migration: uploads a generated CSV of --rows valid customers and migrates it to the demo CRM;
     reports throughput and requires every row created, a balanced reconciliation, and a rerun that
     creates nothing (no duplicates).
  4. Concurrent jobs: CSV, legacy ERP and REST migrations at the same time; all must finish without failures.

Usage (from the repository root, stack running):
    python backend/tests/load/run_load_test.py                 # defaults: 5000 rows, 30 s, 4 users
    python backend/tests/load/run_load_test.py --rows 20000 --duration 60 --users 6
Writes a report to var/test-logs/load-report.md. Exit code 0 = all thresholds met.
"""
from __future__ import annotations

import argparse
import asyncio
import io
import os
import sys
import time
import uuid
from pathlib import Path

import httpx

API = os.environ.get("EIP_TEST_API", "http://127.0.0.1:8000")
BASE = f"{API}/api/v1"
PASSWORD = "Sup3rSecret!x"
ROOT = Path(__file__).resolve().parents[3]
TERMINAL = {"completed", "partially_completed", "failed", "cancelled"}
CSV_HEADER = ("customer_id,first_name,last_name,Email,phone,company,country,lifetime_value,active,signup_date,"
              "city,postal_code,last_modified")
READ_MIX = ["/jobs", "/connectors", "/mappings", "/ops/overview", "/records?page_size=50", "/audit?page_size=50",
            "/dead-letters", "/quarantine", "/reconciliation"]

results: list[tuple[str, bool, str]] = []
report: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, round(p / 100 * (len(s) - 1)))]


def client() -> httpx.Client:
    return httpx.Client(base_url=BASE, timeout=120)


def register(tag: str, org_demo: bool | None, org_headers: dict | None = None) -> httpx.Client:
    c = client()
    for _ in range(5):
        r = c.post("/auth/register", json={"email": f"load-{tag}-{uuid.uuid4().hex[:8]}@example.com",
                                           "password": PASSWORD, "full_name": f"Load {tag}"})
        if r.status_code != 429:
            break
        time.sleep(15)
    r.raise_for_status()
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    if org_demo is not None:
        o = c.post("/orgs", json={"name": f"Load test {tag}", "load_demo": org_demo})
        o.raise_for_status()
        c.headers["X-Org-Id"] = o.json()["id"]
    return c


def wait_job(c: httpx.Client, job_id: str, timeout: float = 1800) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        j = c.get(f"/jobs/{job_id}").json()
        if j["status"] in TERMINAL:
            return j
        time.sleep(1)
    raise TimeoutError(f"job {job_id} still running after {timeout}s")


# --- phase 1 ---------------------------------------------------------------------------------

async def user_loop(headers: dict, rps: float, until: float, lat: list[float], codes: dict[int, int]) -> None:
    async with httpx.AsyncClient(base_url=BASE, headers=headers, timeout=30) as c:
        i = 0
        while time.time() < until:
            path = READ_MIX[i % len(READ_MIX)]
            i += 1
            t0 = time.perf_counter()
            try:
                r = await c.get(path)
                code = r.status_code
            except httpx.HTTPError:
                code = 0
            lat.append((time.perf_counter() - t0) * 1000)
            codes[code] = codes.get(code, 0) + 1
            await asyncio.sleep(max(0.0, 1 / rps - (time.perf_counter() - t0)))


def phase_sustained(owner: httpx.Client, users: int, duration: int, p95_ms: float) -> None:
    print(f"\n=== 1. Sustained API load: {users} users x 4 req/s for {duration}s ===", flush=True)
    headers = []
    for i in range(users):
        c = register(f"reader{i}", None)
        me = c.get("/auth/me").json()
        r = owner.post("/org/members", json={"email": me["email"], "role": "viewer"})
        r.raise_for_status()
        headers.append({"Authorization": c.headers["Authorization"], "X-Org-Id": owner.headers["X-Org-Id"]})
    lat: list[float] = []
    codes: dict[int, int] = {}
    until = time.time() + duration

    async def run() -> None:
        await asyncio.gather(*(user_loop(h, 4.0, until, lat, codes) for h in headers))

    asyncio.run(run())
    total = sum(codes.values())
    errors = sum(n for code, n in codes.items() if code == 0 or code >= 500)
    p50, p95, p99 = pct(lat, 50), pct(lat, 95), pct(lat, 99)
    rate = total / duration
    report.append(f"| Sustained reads | {total} requests, {rate:.1f} req/s, codes {dict(sorted(codes.items()))} | "
                  f"p50 {p50:.0f} ms, p95 {p95:.0f} ms, p99 {p99:.0f} ms, max {max(lat):.0f} ms |")
    check("Sustained load: no server errors", errors == 0, f"{errors} errors in {total} requests")
    check(f"Sustained load: p95 latency < {p95_ms:.0f} ms", p95 < p95_ms, f"p50 {p50:.0f} / p95 {p95:.0f} / p99 {p99:.0f} ms")
    check("Sustained load: no throttling within limits", codes.get(429, 0) == 0, f"{codes.get(429, 0)} x 429")


# --- phase 2 ---------------------------------------------------------------------------------

def phase_throttle(owner: httpx.Client) -> None:
    print("\n=== 2. Throttling: one user bursts above its rate limit ===", flush=True)
    codes: dict[int, int] = {}

    async def burst() -> None:
        async with httpx.AsyncClient(base_url=BASE, headers=dict(owner.headers), timeout=30) as c:
            async def one() -> None:
                try:
                    code = (await c.get("/connector-types")).status_code
                except httpx.HTTPError:
                    code = 0
                codes[code] = codes.get(code, 0) + 1
            # Fixed 60 s windows: a burst can straddle a boundary, so keep going until throttled (max 3000).
            for _ in range(30):
                await asyncio.gather(*(one() for _ in range(100)))
                if codes.get(429, 0) > 0 and sum(codes.values()) >= 800:
                    break

    asyncio.run(burst())
    errors = sum(n for code, n in codes.items() if code == 0 or code >= 500)
    report.append(f"| Burst ({sum(codes.values())} requests, 100 concurrent) | codes {dict(sorted(codes.items()))} | |")
    check("Burst: requests above the limit get 429", codes.get(429, 0) > 0, f"{codes}")
    check("Burst: no server errors under overload", errors == 0, f"{errors} errors")
    time.sleep(61)   # let the per-user and per-address windows reset


# --- phase 3 ---------------------------------------------------------------------------------

def make_csv(rows: int, token: str) -> bytes:
    out = io.StringIO()
    out.write(CSV_HEADER + "\n")
    for i in range(rows):
        out.write(f"LT{token}-{i:06d},Load{i},Tester,load{token}.{i}@example.com,+1 415 555 {i % 10000:04d},"
                  f"Acme {i % 50},United States,{(i % 5000) + 0.5},Yes,2023-01-15,San Francisco,94105,"
                  f"2026-11-01T10:00:00Z\n")
    return out.getvalue().encode()


def phase_bulk(owner: httpx.Client, rows: int) -> None:
    print(f"\n=== 3. Bulk migration: {rows} rows CSV -> CRM ===", flush=True)
    token = uuid.uuid4().hex[:6]
    data = make_csv(rows, token)
    up = owner.post("/files", files={"file": (f"load-{rows}.csv", io.BytesIO(data), "text/csv")})
    up.raise_for_status()
    mapping = next(m for m in owner.get("/mappings").json()["items"] if m["name"] == "[DEMO] CSV customers → CRM")
    conn = owner.get(f"/connectors/{mapping['source_connector_id']}").json()
    cfg = {**conn["config"], "file_key": up.json()["storage_key"], "file_name": f"load-{rows}.csv"}
    owner.patch(f"/connectors/{conn['id']}", json={"config": cfg}).raise_for_status()

    t0 = time.time()
    r = owner.post("/jobs", json={"mapping_id": mapping["id"], "batch_size": 200, "mode": "full"})
    r.raise_for_status()
    job = wait_job(owner, r.json()["id"])
    secs = time.time() - t0
    s = job["stats"]
    rate = rows / secs if secs else 0
    report.append(f"| Bulk CSV migration | {rows} rows in {secs:.1f} s ({rate:.0f} rows/s), status {job['status']} | "
                  f"created {s.get('created')}, quarantined {s.get('quarantined')}, dead-lettered {s.get('dead_lettered')} |")
    check("Bulk: job completed", job["status"] == "completed", f"status {job['status']}")
    check("Bulk: every row created", s.get("created") == rows, f"created {s.get('created')} of {rows}")
    # The report is written just after the job turns final; give slow machines time to finish it.
    rec: list = []
    for _ in range(180):
        rec = owner.get("/reconciliation", params={"job_id": job["id"]}).json()["items"]
        if rec:
            break
        time.sleep(1)
    check("Bulk: reconciliation balanced", bool(rec) and rec[0]["balanced"] is True,
          str(rec[0]["summary"]) if rec else "no report")

    t1 = time.time()
    rr = owner.post(f"/jobs/{job['id']}/rerun")
    rr.raise_for_status()
    again = wait_job(owner, rr.json()["id"])
    s2 = again["stats"]
    report.append(f"| Bulk rerun (idempotency) | {time.time() - t1:.1f} s | created {s2.get('created')}, "
                  f"unchanged {s2.get('unchanged')} |")
    check("Bulk: rerun creates no duplicates", s2.get("created") == 0 and s2.get("unchanged") == rows,
          f"created {s2.get('created')}, unchanged {s2.get('unchanged')}")
    check(f"Bulk: throughput reported ({rate:.0f} rows/s)", rate > 0)


# --- phase 4 ---------------------------------------------------------------------------------

def phase_concurrent(owner: httpx.Client) -> None:
    print("\n=== 4. Concurrent jobs: CSV + legacy ERP + REST at once ===", flush=True)
    maps = {m["name"]: m for m in owner.get("/mappings").json()["items"]}
    ids = []
    t0 = time.time()
    for name in ["[DEMO] CSV customers → CRM", "[DEMO] Legacy ERP → CRM", "[DEMO] Contacts API → CRM"]:
        r = owner.post("/jobs", json={"mapping_id": maps[name]["id"], "mode": "full"})
        r.raise_for_status()
        ids.append((name, r.json()["id"]))
    jobs = [(name, wait_job(owner, jid)) for name, jid in ids]
    secs = time.time() - t0
    for name, j in jobs:
        report.append(f"| Concurrent: {name} | status {j['status']} | {j['stats']} |")
        check(f"Concurrent: {name} finished without failure", j["status"] in ("completed", "partially_completed")
              and j["stats"].get("dead_lettered", 0) == 0, j["status"])
    check("Concurrent: all three finished", len(jobs) == 3, f"{secs:.1f} s")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rows", type=int, default=5000)
    ap.add_argument("--duration", type=int, default=30)
    ap.add_argument("--users", type=int, default=4)
    ap.add_argument("--p95-ms", type=float, default=1500)
    a = ap.parse_args()
    try:
        httpx.get(f"{API}/readyz", timeout=5).raise_for_status()
    except httpx.HTTPError:
        print(f"API not reachable at {API}; start the stack first.")
        return 2

    owner = register("owner", True)
    before = owner.get("/org/demo/target").json()
    owner.post("/org/demo/target", json={"rate_limit_every": 0, "flaky_outage": False}).raise_for_status()
    started = time.time()
    try:
        phase_sustained(owner, a.users, a.duration, a.p95_ms)
        phase_throttle(owner)
        phase_bulk(owner, a.rows)
        phase_concurrent(owner)
    except Exception as exc:  # noqa: BLE001 - report any crash as a failed phase
        check("Load test ran to completion", False, f"{type(exc).__name__}: {exc}")
    finally:
        owner.post("/org/demo/target", json={k: before[k] for k in ("rate_limit_every", "flaky_outage",
                                                                    "retry_after_seconds") if k in before})

    failed = [r for r in results if not r[1]]
    out = ROOT / "var" / "test-logs" / "load-report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Load test report", "", f"Run: {time.strftime('%Y-%m-%d %H:%M:%S')}, total {time.time() - started:.0f} s, "
             f"rows {a.rows}, users {a.users}, duration {a.duration} s", "", "| Phase | Load | Result |", "|---|---|---|",
             *report, "", "## Checks", "", *[f"- {'PASS' if ok else 'FAIL'}: {n} {d}" for n, ok, d in results]]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nReport: {out}")
    print("ALL LOAD CHECKS PASSED" if not failed else f"{len(failed)} LOAD CHECK(S) FAILED")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
