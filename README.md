# Enterprise Integration & Data Migration Platform

A multi-tenant platform that moves records between business systems, typically from legacy files, databases and
APIs into modern applications. The data is validated, transformed, deduplicated, retried, made replayable,
conflict-aware and reconciled along the way.

It has two parts:
- **`packages/integration_core/`**, the reusable integration package (`integration-core` 0.1.1). It is
  framework-free and independently installable, and it is the foundation for Project 2. See `AGENTS.md` and
  `docs/architecture/`.
- **The platform app**:
  - a FastAPI control plane;
  - a PostgreSQL-backed worker;
  - a Next.js operator UI;
  - local simulated systems for the demo.

## Capabilities
- **Connectors:**
  - CSV upload: delimiters, encodings, malformed-row reporting, row references.
  - Legacy SQL (SQLite): read-only, chunked, cursor/incremental.
  - REST source: API key, OAuth2 client-credentials or refresh token, pagination, timeouts, rate limits.
  - REST target: idempotent upserts.
  - Signed webhooks.
  - Simulated CRM target `[DEMO]`: real persistence, with simulated 429s and outages.
- **Credentials:** encrypted at rest and bound to tenant and credential, write-only through the API, rotatable,
  shown only as a fingerprint.
- **Mappings:**
  - versioned and immutable, with restore;
  - 22 registered transformations, with no code execution;
  - a visual editor with a live preview showing original and transformed values and a per-step trace;
  - spec validation.
- **Canonical entities:** field-level rules (email, phone, country/currency codes, ranges, patterns, enums), all
  validated before any write.
- **Sync jobs:**
  - full or incremental;
  - checkpointed batches committed atomically and resumable;
  - bounded retry with exponential backoff, jitter and Retry-After;
  - concurrency limits per org and per connector;
  - cancel and rerun;
  - states `queued`, `running`, `retry_waiting`, `partially_completed`, `completed`, `failed`, `cancelled`.
- **Delivery:** at-least-once with idempotent processing. This relies on idempotency keys (unique DB constraint),
  `Idempotency-Key` headers, record-state content hashes and stale-update protection. It never claims
  exactly-once delivery.
- **Exceptions:**
  - quarantine with field-level reasons, reprocessed with a corrected mapping;
  - dead-letter queue with replay eligibility, controlled replay and discard-with-reason;
  - conflicts (`source_wins`, `target_wins`, `newest_wins`, `manual`, per-field policies) using three-way
    detection, so nothing is silently overwritten.
- **Reconciliation:** generated after every job. Every source record is accounted for, and written records are
  verified against the live target. Exports to CSV (formula-injection safe) or JSON.
- **Webhooks:** HMAC-SHA256 signatures, timestamp tolerance, replay protection and event-ID dedup. Events go
  through the same pipeline as batch jobs.
- **Security:**
  - scrypt password hashing and account lockout;
  - 15-minute JWT access tokens, plus rotating refresh tokens in an httpOnly cookie with reuse detection;
  - RBAC: owner, admin, operator, viewer;
  - PostgreSQL RLS;
  - an append-only audit log;
  - SSRF and DNS-rebinding protection;
  - redaction everywhere;
  - safe error messages that carry correlation IDs;
  - API rate limiting.
- **Observability:** structured JSON logs, correlation IDs, Prometheus `/metrics`, `/healthz` and `/readyz`,
  operational events (rate limits, auth refreshes, connector errors), and connector health checks.
- **UI (25+ screens):**
  - Operations: dashboard, jobs, job, batch and record detail, record explorer, health.
  - Exceptions: quarantine, DLQ, replay, conflicts, reconciliation.
  - Configuration: connectors (catalog, create, detail), mappings (list, create, editor, history), entities,
    webhooks, credentials.
  - Administration: audit, members and roles, settings, guided demo.

## Local setup
Prerequisites: Python 3.12, Node 20+, Docker (or a local PostgreSQL 16 and Redis 7).

```bash
make setup          # venv + editable integration-core + backend, npm install
make infra          # docker compose: postgres:16 (roles eip / eip_app) + redis:7
make migrate        # alembic upgrade head (owner role); creates RLS policies and grants
```
Then run each of these in its own terminal:
```bash
make demo-systems   # :8100 simulated CRM + legacy OAuth2 API (DEMO)
make api            # :8000 FastAPI (OpenAPI docs at /api/docs)
make worker         # background worker
make web            # :3000 web UI
```
Open http://localhost:3000, register, and create an organization with **"Load the demo workspace"** ticked.

**Windows / PowerShell: one command instead of the steps above** (after `scripts\test-all.ps1` has run once to
install everything):
```powershell
powershell -ExecutionPolicy Bypass -File scripts\run-app.ps1
```
It starts PostgreSQL/Redis, applies migrations, starts the demo systems, API,
worker and web app, and opens the browser. If another program already uses one of its ports (3000, 8000, 8100,
5432, 6379), it uses the next free one and prints the address. Ctrl+C stops everything; data is kept. Logs are in `var/logs/`.

Configuration lives in `EIP_*` environment variables. See `.env.example`. Outside `EIP_ENVIRONMENT=development`
the API refuses to start unless all of these hold:
- `EIP_JWT_SECRET` is set;
- `EIP_CREDENTIAL_KEYS` is set;
- `EIP_DEV_ALLOWED_HOSTS` is empty.

## Demo: messy customer migration (all numbers come from real processing)
Follow **Demo guide** in the UI, or these steps:
1. **Inspect the source.** `[DEMO] Messy customer CSV` has 32 rows containing:
   - invalid, missing and N/A emails;
   - an impossible date (`31-31-2023`);
   - a negative value;
   - an unknown country;
   - a non-boolean flag;
   - a missing column;
   - an empty ID;
   - a duplicate customer;
   - a newer revision of one customer.
2. **Preview the mapping.** Open `[DEMO] CSV customers → CRM` and click **Preview on live sample**. It shows
   original and transformed values, with validation errors per record.
3. **Turn on instability.** In Demo guide → Simulated CRM behaviour, start the outage: "flaky" records get
   HTTP 503. Keep the 429 rate limit (every 7th write, Retry-After 1 s).
4. **Run the job.** It ends `partially_completed`. In the verified run: 32 rows → 19 created, 1 updated,
   1 unchanged, 9 quarantined and 2 dead-lettered, with 8 retries and 3 rate-limited responses, all honoured.
5. **Quarantine.** The 9 rows show field-level reasons and were never sent to the CRM.
6. **Failed records.** CUST-010 and CUST-025 are DLQ entries marked replay-eligible.
7. **Replay.** End the outage, select the two failures and replay. Result: 2 created.
8. **No duplicates.** Rerun the job. Result: 0 created, 22 unchanged, 1 stale. The CRM still holds exactly the
   successfully synced records.
9. **Reconciliation.** The report is balanced: every row accounted for and all written records verified in the
   CRM. Export it as CSV or JSON.
10. **Conflict (optional).** Use **Simulate a CRM user edit** on a synced record, change the same field at the
    source, and rerun. With the `manual` policy the record goes to **Conflicts** for a per-field decision.
11. **Other sources.**
    - `[DEMO] Legacy ERP → CRM` (SQLite, 60 rows: 56 created and 4 quarantined; an incremental rerun reads 0).
    - `[DEMO] Contacts API → CRM` (OAuth2, 25 created; an incremental rerun reads 0).
    - Webhooks → **Send signed test event**.

Every object created by the demo is prefixed `[DEMO]`, flagged `is_demo` and shown with a **DEMO DATA** badge.

## API overview (`/api/v1`, OpenAPI at `/api/docs`)
| Area | Endpoints |
|---|---|
| Auth | `POST auth/register`, `auth/login`, `auth/refresh`, `auth/logout`, `auth/change-password`; `GET auth/me` |
| Orgs | `GET/POST orgs`; `GET/PATCH org`; `org/members` (CRUD); `GET roles`; `POST org/demo`; `GET/POST org/demo/target`; `POST org/demo/target/edit` |
| Connectors | `GET connector-types`; `connectors` (CRUD); `POST connectors/{id}/test`; `GET connectors/{id}/entities`, `/sample`, `/target-records`; `POST/GET files`; `credentials` (CRUD) + `POST credentials/{id}/rotate` |
| Mappings | `GET transformations`; `GET/POST entities`; `mappings` (CRUD); `mappings/{id}/versions` (list, save, restore); `POST mappings/{id}/validate`, `/preview`; `GET mappings/{id}/source-fields` |
| Jobs | `GET/POST jobs`; `GET jobs/{id}`; `POST jobs/{id}/cancel`, `/rerun`; `GET jobs/{id}/batches`, `batches/{id}`, `records`, `records/{id}` |
| Exceptions | `GET quarantine`; `POST quarantine/reprocess`, `/discard`; `GET dead-letters`; `POST dead-letters/replay`, `/discard`; `GET conflicts`, `conflicts/{id}`; `POST conflicts/{id}/resolve`, `/dismiss` |
| Ops | `GET reconciliation`, `reconciliation/{id}`, `reconciliation/{id}/export?format=csv\|json`; `POST jobs/{id}/reconciliation`; `GET audit`, `ops/overview`, `ops/connector-health`, `ops/events` |
| Webhooks | `POST webhooks/{org_id}/{connector_id}` (public, signed); `GET webhook-connectors`, `webhook-connectors/{id}/events`; `POST webhook-connectors/{id}/test-event`, `/rotate-secret` |

Metrics:
- `eip_http_requests_total`
- `eip_http_request_seconds`
- `eip_records_processed_total`
- `eip_jobs_finished_total`
- `eip_retries_total`
- `eip_rate_limited_total`
- `eip_connector_http_requests_total`
- `eip_batch_seconds`
- `eip_webhooks_total`

## Phase ledger
| Phase | Scope | Status |
|---|---|---|
| 0 | Repository, stack decisions, structure | Done |
| 1 | `integration-core` package skeleton, errors, context, canonical envelope | Done |
| 2 | Security primitives: credentials, encryption, redaction, URL policy | Done |
| 3 | Mapping engine + transform registry; validation framework | Done |
| 4 | Reliability: retry, idempotency, cursors, rate limiting, DLQ, conflicts, reconciliation, pipeline | Done |
| 5 | Connector SDK + CSV, SQLite, REST source/target, webhook, demo target | Done |
| 6 | Database schema, migrations, RLS, immutability triggers | Done |
| 7 | Auth, organizations, RBAC, audit | Done |
| 8 | Connectors, credentials and files API | Done |
| 9 | Mappings, entities, preview API | Done |
| 10 | Task queue, worker, job runner, checkpoints | Done |
| 11 | Quarantine, DLQ, replay, conflicts, reconciliation, webhooks | Done |
| 12 | Demo systems + demo workspace + sample data | Done |
| 13 | Operator web UI (all screens) | Done |
| 14 | Local dev tooling (compose, env, Makefile), demo polish | Done |
| 15 | Documentation, reuse guides, release | Done |

## Free hosting (portfolio demo)
Vercel (web app) + one Render free web service (API, worker and DEMO systems together) + Neon (database and
uploaded files) + optional Upstash (rate limiting). Step-by-step guide: [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).
Files: `Dockerfile`, `render.yaml`, `backend/start-hosted.sh`, `scripts/neon-setup.sql`, `frontend/proxy.ts`.

## Testing

Three suites, from fastest to most complete:

| Suite | Command | Needs | Covers |
|---|---|---|---|
| Lint + code security scan | `make lint` | nothing | `ruff` with bugbear, async and bandit security rules (`ruff.toml`) |
| Dependency vulnerability audit | `make audit` | network | `pip-audit` (Python) and `npm audit` (frontend) against known-vulnerability databases |
| Core unit tests | `make test-core` | nothing | `integration-core` (177 tests, coverage must stay >= 85%, currently 90%): mapping, validation, security/SSRF, auth, webhooks, authz, storage, retry, idempotency, conflicts, reconciliation, pipeline, all connectors, pagination, logging/redaction |
| API integration tests | `make test-api` | infra, demo-systems, api, worker | auth, RBAC, tenant isolation, secrets, SSRF, webhooks, full CSV migration flow, incremental runs, audit |
| Conflict tests | `make test-api` | same | manual policy holds conflicts, per-field resolution (target or source), dismiss, `source_wins` overwrite, cross-tenant denial |
| Security tests | `make test-api` | same | forged/expired/`alg=none` tokens, logout revocation, SQL/script injection payloads, malformed bodies, privilege escalation, member removal, upload abuse, CORS, security headers, oversized bodies, login rate limiting |
| UI smoke test | `make test-ui` | full stack + built web app | every screen, live preview, a job run from the UI |
| Load test | `make test-load` | full stack (about 4 minutes) | sustained multi-user API load (p95 latency), throttling under bursts, 5,000-row migration throughput with reconciliation and duplicate-free rerun, concurrent jobs; report in `var/test-logs/load-report.md` |

**One command for everything** (Windows PowerShell 5.1+, or PowerShell 7 on any OS), run from the repository root
with Docker running:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\test-all.ps1
```
It checks prerequisites, installs dependencies, runs the core tests with coverage, the reuse-guide examples, the
standalone example, the frontend type check and build, starts PostgreSQL/Redis (docker compose), the demo systems,
API, worker and web app, runs the API and browser tests, stops everything and prints a PASS/FAIL summary
(logs in `var/test-logs/`). If another program already uses 5432/6379, it runs this project's PostgreSQL/Redis
containers on 55432/56379 instead (`EIP_PG_PORT`/`EIP_REDIS_PORT` in `docker-compose.yml`). Options: `-KeepRunning`, `-SkipInfra`, `-SkipPlaywrightInstall`.

`make test` runs all three and `scripts/check_reuse_guide.py`. The API suite skips itself when the API is not
reachable (`EIP_TEST_API` overrides `http://127.0.0.1:8000`). The UI test needs Playwright with Chromium
(install once with `make test-ui-deps`, which runs `npm install --no-save playwright` and `npx playwright install chromium` in `frontend/`); `EIP_WEB_URL` overrides `http://localhost:3000`.
The API and UI suites create uniquely named users and organizations, so they can be rerun against the same database.

## Known limitations and deferred items
- **Demo chaos settings are global** to the local demo-systems service, not per tenant. They only affect the
  `[DEMO]` CRM.
- **No scheduler** for periodic jobs. Jobs start from the UI or API, or from webhooks.
- **OAuth2 authorization-code (browser consent) flow** is not implemented. Client-credentials and refresh-token
  grants are supported.
- **No circuit breaker.** Bounded retries, rate limiting and the DLQ cover outages.
- **Object storage** uses the local tenant-prefixed `LocalObjectStore`. An S3 implementation of the
  `ObjectStore` protocol is not included.
- **OpenTelemetry** is not wired directly. `MetricsHook` and the lifecycle event listeners are the integration
  points.
- **Outbound event records** are not a separate table. Per-record write results and operational events cover them.
- **Testing scope:** the API, UI and load suites run against a live local stack rather than disposable containers,
  and there is no CI pipeline (deployment work is out of scope). The security suite is automated adversarial
  testing, not a substitute for a professional penetration test. Load figures depend on the machine.
- **No deployment or cloud infrastructure,** by instruction. `docker-compose.yml` is for local development only.
