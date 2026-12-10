"""DEMO SYSTEMS — simulated external systems for local demonstrations (not part of the product).

* ``/crm``        — a CRM target with real SQLite persistence, Idempotency-Key support,
                    API-key auth, simulated rate limits (429 + Retry-After) and a simulated
                    outage for records whose email contains "flaky".
* ``/legacy-api`` — a legacy REST source protected by OAuth2 client credentials, paginated.

Run: ``uvicorn demo_systems.app:app --host 127.0.0.1 --port 8100``
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import FastAPI, Form, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

DB_PATH = os.environ.get("DEMO_CRM_DB", os.path.join(os.path.dirname(__file__), "..", "var", "demo_crm.sqlite"))
CRM_API_KEY = os.environ.get("DEMO_CRM_API_KEY", "demo-crm-key")
OAUTH_CLIENT_ID = os.environ.get("DEMO_OAUTH_CLIENT_ID", "demo-client")
OAUTH_CLIENT_SECRET = os.environ.get("DEMO_OAUTH_CLIENT_SECRET", "demo-secret")

app = FastAPI(title="Demo external systems (SIMULATED)", version="1.0")
_lock = threading.Lock()
_chaos: dict[str, Any] = {"rate_limit_every": 7, "retry_after_seconds": 1, "flaky_outage": True, "write_count": 0}
_tokens: dict[str, float] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _db() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE IF NOT EXISTS customers (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT UNIQUE NOT NULL,"
              " data TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,"
              " updated_by TEXT NOT NULL DEFAULT 'api')")
    c.execute("CREATE TABLE IF NOT EXISTS idempotency (key TEXT PRIMARY KEY, status INTEGER NOT NULL, body TEXT NOT NULL,"
              " created_at TEXT NOT NULL)")
    return c


def _record(row: sqlite3.Row) -> dict[str, Any]:
    return {**json.loads(row["data"]), "id": row["id"], "key": row["key"], "version": row["version"],
            "created_at": row["created_at"], "updated_at": row["updated_at"], "updated_by": row["updated_by"]}


def _check_key(x_api_key: str | None) -> None:
    if not x_api_key or not secrets.compare_digest(x_api_key, CRM_API_KEY):
        raise HTTPException(401, detail="invalid api key")


# ------------------------------------------------------------------ CRM target
@app.get("/crm/health")
def crm_health(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _check_key(x_api_key)
    return {"status": "ok", "system": "demo-crm", "simulated": True}


@app.get("/crm/customers")
def crm_list(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500),
             x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _check_key(x_api_key)
    with _lock, _db() as c:
        total = c.execute("SELECT count(*) FROM customers").fetchone()[0]
        rows = c.execute("SELECT * FROM customers ORDER BY id LIMIT ? OFFSET ?", (limit, offset)).fetchall()
    return {"data": [_record(r) for r in rows], "total": total, "offset": offset, "limit": limit}


@app.get("/crm/customers/{key}")
def crm_get(key: str, x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _check_key(x_api_key)
    with _lock, _db() as c:
        row = c.execute("SELECT * FROM customers WHERE key=?", (key,)).fetchone()
    if row is None:
        raise HTTPException(404, detail="not found")
    return {"record": _record(row)}


@app.put("/crm/customers/{key}")
async def crm_upsert(key: str, request: Request, x_api_key: str | None = Header(default=None),
                     idempotency_key: str | None = Header(default=None)) -> JSONResponse:
    _check_key(x_api_key)
    body = await request.json()
    if not isinstance(body, dict):
        return JSONResponse({"error": "body must be an object"}, status_code=400)
    with _lock:
        if idempotency_key:
            with _db() as c:
                prev = c.execute("SELECT status, body FROM idempotency WHERE key=?", (idempotency_key,)).fetchone()
            if prev is not None:
                return JSONResponse(json.loads(prev["body"]), status_code=prev["status"],
                                    headers={"Idempotent-Replayed": "true"})
        _chaos["write_count"] += 1
        n = _chaos["rate_limit_every"]
        if n and _chaos["write_count"] % n == 0:
            return JSONResponse({"error": "rate limit exceeded (simulated)"}, status_code=429,
                                headers={"Retry-After": str(_chaos["retry_after_seconds"])})
        if _chaos["flaky_outage"] and "flaky" in str(body.get("email", "")).lower():
            return JSONResponse({"error": "upstream shard unavailable (simulated outage)"}, status_code=503)
        clean = {k: v for k, v in body.items() if k not in ("id", "key", "version", "created_at", "updated_at", "updated_by")}
        with _db() as c:
            row = c.execute("SELECT * FROM customers WHERE key=?", (key,)).fetchone()
            now = _now()
            if row is None:
                c.execute("INSERT INTO customers (key, data, created_at, updated_at) VALUES (?,?,?,?)",
                          (key, json.dumps(clean), now, now))
                status, result = 201, "created"
            elif json.loads(row["data"]) == clean:
                status, result = 200, "unchanged"
            else:
                c.execute("UPDATE customers SET data=?, version=version+1, updated_at=?, updated_by='api' WHERE key=?",
                          (json.dumps(clean), now, key))
                status, result = 200, "updated"
            rec = _record(c.execute("SELECT * FROM customers WHERE key=?", (key,)).fetchone())
            resp = {"result": result, "record": rec}
            if idempotency_key:
                c.execute("INSERT OR IGNORE INTO idempotency VALUES (?,?,?,?)",
                          (idempotency_key, status, json.dumps(resp), now))
    return JSONResponse(resp, status_code=status)


@app.patch("/crm/customers/{key}")
async def crm_manual_edit(key: str, request: Request, x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    """Simulates a CRM user editing a record directly (creates conflicts for the next sync)."""
    _check_key(x_api_key)
    changes = await request.json()
    with _lock, _db() as c:
        row = c.execute("SELECT * FROM customers WHERE key=?", (key,)).fetchone()
        if row is None:
            raise HTTPException(404, detail="not found")
        data = {**json.loads(row["data"]), **{k: v for k, v in changes.items() if k not in ("id", "key")}}
        c.execute("UPDATE customers SET data=?, version=version+1, updated_at=?, updated_by='crm-user' WHERE key=?",
                  (json.dumps(data), _now(), key))
        return {"record": _record(c.execute("SELECT * FROM customers WHERE key=?", (key,)).fetchone())}


@app.get("/crm/_admin/chaos")
def chaos_get(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _check_key(x_api_key)
    return dict(_chaos)


@app.post("/crm/_admin/chaos")
async def chaos_set(request: Request, x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _check_key(x_api_key)
    body = await request.json()
    with _lock:
        if "rate_limit_every" in body:
            _chaos["rate_limit_every"] = max(0, int(body["rate_limit_every"]))
        if "flaky_outage" in body:
            _chaos["flaky_outage"] = bool(body["flaky_outage"])
        if "retry_after_seconds" in body:
            _chaos["retry_after_seconds"] = max(0, min(10, int(body["retry_after_seconds"])))
    return dict(_chaos)


@app.post("/crm/_admin/reset")
def crm_reset(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _check_key(x_api_key)
    with _lock, _db() as c:
        c.execute("DELETE FROM customers")
        c.execute("DELETE FROM idempotency")
        _chaos.update({"rate_limit_every": 7, "flaky_outage": True, "write_count": 0})
    return {"status": "reset"}


# ------------------------------------------------------------------ legacy REST source (OAuth2)
_FIRST = ["Asha", "Ben", "Chen", "Dana", "Eli", "Fatima", "Goran", "Hana", "Ivan", "Jo", "Kofi", "Lena", "Mateo",
          "Nia", "Omar", "Priya", "Quinn", "Rosa", "Sven", "Tara", "Uma", "Viktor", "Wen", "Xavi", "Yara"]
_LAST = ["Iyer", "Okafor", "Li", "Novak", "Brennan", "Haddad", "Petrov", "Sato", "Ivanova", "Kim", "Mensah", "Berg",
         "Rossi", "Adeyemi", "Farouk", "Sharma", "Doyle", "Garcia", "Lund", "Walsh", "Rao", "Popescu", "Zhang",
         "Moreno", "Costa"]
_BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _contacts() -> list[dict[str, Any]]:
    out = []
    for i in range(25):
        out.append({
            "contact_id": f"LC-{1000 + i}",
            "name": {"first": _FIRST[i], "last": _LAST[i]},
            "emails": [f"{_FIRST[i].lower()}.{_LAST[i].lower()}@legacy-example.com"],
            "phone": f"+1 555 01{i:02d}",
            "org": {"name": ["Northwind", "Contoso", "Fabrikam", "Initech", "Globex"][i % 5] + " Ltd"},
            "address": {"city": ["austin", "berlin", "pune", "leeds", "lyon"][i % 5], "zip": f"{10000 + i * 37}",
                        "country": ["US", "DE", "IN", "GB", "FR"][i % 5]},
            "status": "active" if i % 6 else "inactive",
            "balance": f"{(i * 1234.5) % 9000:.2f}",
            "created": (_BASE + timedelta(days=i)).date().isoformat(),
            "modified_at": (_BASE + timedelta(days=i, hours=3)).isoformat(),
        })
    return out


@app.post("/legacy-api/oauth/token")
def oauth_token(grant_type: str = Form(...), client_id: str = Form(""), client_secret: str = Form(""),
                scope: str | None = Form(None)) -> dict[str, Any]:
    if grant_type != "client_credentials":
        raise HTTPException(400, detail="unsupported_grant_type")
    if not (secrets.compare_digest(client_id, OAUTH_CLIENT_ID) and secrets.compare_digest(client_secret, OAUTH_CLIENT_SECRET)):
        raise HTTPException(401, detail="invalid_client")
    tok = secrets.token_urlsafe(24)
    _tokens[tok] = time.time() + 600
    return {"access_token": tok, "token_type": "Bearer", "expires_in": 600}


def _check_bearer(authorization: str | None) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, detail="missing bearer token")
    exp = _tokens.get(authorization[7:])
    if exp is None or exp < time.time():
        raise HTTPException(401, detail="invalid or expired token")


@app.get("/legacy-api/v1/contacts")
def contacts(page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100), modified_since: str | None = None,
             authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _check_bearer(authorization)
    items = _contacts()
    if modified_since:
        items = [c for c in items if c["modified_at"] > modified_since]
    start = (page - 1) * page_size
    total_pages = max(1, -(-len(items) // page_size))
    return {"items": items[start:start + page_size], "page": page, "total_pages": total_pages, "total": len(items)}
