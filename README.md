# Enterprise Integration & Data Migration Platform

**Move messy business data from old systems into new ones, safely, without losing or duplicating a single record.**

[![Live demo](https://img.shields.io/badge/Live%20demo-gaurik--eip.vercel.app-black?logo=vercel)](https://gaurik-eip.vercel.app)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-RLS-4169E1?logo=postgresql&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![Tests](https://img.shields.io/badge/core%20tests-177%20passing-brightgreen)
![Coverage](https://img.shields.io/badge/coverage-90%25-brightgreen)

A multi-tenant integration platform that pulls records from CSV files, legacy SQL databases and REST APIs, then
validates, transforms, deduplicates and writes them to a target system. Bad rows are quarantined with
field-level reasons, failed writes are retried and can be replayed, conflicting edits are never silently
overwritten, and every run ends with a reconciliation report that accounts for every source record.

> **Try it:** open **[gaurik-eip.vercel.app](https://gaurik-eip.vercel.app)**, create an account, and tick
> **"Load the demo workspace"**. The backend runs on a free server that sleeps when idle, so the **first request
> can take up to a minute**. After that it is fast.

---

## Why this project

Data migrations fail in boring, expensive ways: a CSV with a broken date, an API that rate-limits halfway
through, a rerun that creates duplicates, a target record someone edited by hand. This platform treats each of
those as a first-class case instead of an afterthought:

| Real-world problem | How the platform handles it |
|---|---|
| Dirty source data (bad emails, impossible dates, missing columns) | Validated **before** any write; bad rows go to **quarantine** with per-field reasons and can be reprocessed with a corrected mapping |
| Target API outages and `429` rate limits | Bounded retries with exponential backoff, jitter and `Retry-After`; anything still failing lands in a **dead-letter queue** you can replay |
| Reruns creating duplicates | Idempotency keys (DB unique constraint), `Idempotency-Key` headers and content hashes: a rerun reports *unchanged*, not *created* |
| Someone edited the record in the target system | Three-way **conflict detection** with `source_wins`, `target_wins`, `newest_wins`, `manual` and per-field policies |
| "Did everything actually arrive?" | A **reconciliation report** after every job, verified against the live target, exportable as CSV/JSON |
| Many customers on one system | PostgreSQL **Row-Level Security**: one tenant can never read, replay or export another tenant's data |

## Highlights

- **Reusable core package.** `packages/integration_core/` (`integration-core` 0.1.1) is a framework-free,
  independently installable library (mapping engine, validation, connectors, retry, idempotency, conflicts,
  reconciliation, security). The web platform is built on top of it.
- **Reliable job engine.** A PostgreSQL task queue (`FOR UPDATE SKIP LOCKED` with leases), checkpointed batches
  committed atomically, resumable jobs, per-org and per-connector concurrency limits, cancel and rerun.
  At-least-once delivery with idempotent processing; it never claims exactly-once.
- **Security by default.** Encrypted, write-only credentials shown only as a fingerprint; SSRF and DNS-rebinding
  protection on every outbound URL; HMAC-signed webhooks with replay protection; RBAC (owner, admin, operator,
  viewer); rotating refresh tokens with reuse detection; an append-only audit log; redaction in logs and errors.
- **No-code mapping editor.** Versioned, immutable mappings with 22 safe transformations (no code execution) and a
  live preview that shows original vs. transformed values with a per-step trace.
- **Operator UI with 25+ screens.** Dashboard, jobs, record explorer, quarantine, DLQ, conflicts,
  reconciliation, connectors, mappings, webhooks, audit, members and a guided demo.
- **Observable.** Structured JSON logs with correlation IDs, Prometheus `/metrics`, health/readiness probes and
  connector health checks.
- **Tested.** 177 core unit tests (90% coverage), plus API integration, security, conflict, browser UI and load
  test suites.

## Architecture

```mermaid
flowchart LR
    U[Browser] --> W["Next.js operator UI<br/>(Vercel)"]
    W -- "/api proxy" --> A["FastAPI control plane"]
    subgraph Backend["Backend service (Render)"]
        A --> Q[(Task queue)]
        Q --> K["Worker<br/>job runner"]
        K --> C["integration-core<br/>map · validate · retry · dedupe"]
    end
    C --> S1[CSV files]
    C --> S2[Legacy SQL]
    C --> S3[REST APIs / webhooks]
    C --> T["Target system<br/>(simulated CRM in the demo)"]
    A & K --> DB[("PostgreSQL + RLS<br/>(Neon)")]
```

**Job pipeline:** read source → map & transform → validate against the canonical entity → dedupe / idempotency
check → detect conflicts → write to target (retry, rate-limit aware) → record outcome → reconcile.
Every record ends in exactly one state: created, updated, unchanged, quarantined, dead-lettered, conflicted or
stale.

## Tech stack

| Layer | Technology |
|---|---|
| Backend API | Python 3.12, FastAPI, SQLAlchemy (async), Alembic, Pydantic |
| Database | PostgreSQL 16+ with Row-Level Security; non-bypass app role; immutability triggers |
| Background jobs | PostgreSQL task queue + async worker (no broker needed) |
| Rate limiting | Redis (optional; falls back to in-process) |
| Frontend | Next.js 16, React 19, TypeScript |
| Testing | pytest, Playwright, custom load test, ruff (bugbear + bandit rules), pip-audit, npm audit |
| Hosting (demo) | Vercel + Render (Docker) + Neon |

## Demo walkthrough (every number comes from real processing)

Follow the **Demo guide** page in the app, or these steps:

1. **Inspect the source.** `[DEMO] Messy customer CSV` has 32 rows with invalid/missing emails, an impossible
   date (`31-31-2023`), a negative value, an unknown country, a non-boolean flag, a missing column, an empty ID,
   a duplicate customer and a newer revision of one customer.
2. **Preview the mapping.** Open `[DEMO] CSV customers → CRM` and click **Preview on live sample** to see
   original and transformed values and per-record validation errors.
3. **Turn on instability.** In Demo guide → Simulated CRM behaviour, start the outage ("flaky" records get
   HTTP 503). The CRM also rate-limits every 7th write with `429` and `Retry-After: 1`.
4. **Run the job.** It ends `partially_completed`: 32 rows → 19 created, 1 updated, 1 unchanged, 9 quarantined,
   2 dead-lettered, with 8 retries and 3 rate-limited responses honoured.
5. **Quarantine.** The 9 bad rows show field-level reasons and were never sent to the CRM.
6. **Replay.** End the outage, select the 2 dead-lettered records (CUST-010, CUST-025) and replay → 2 created.
7. **No duplicates.** Rerun the job → 0 created, 22 unchanged, 1 stale.
8. **Reconciliation.** The report is balanced: every row accounted for, every written record verified in the
   CRM. Export it as CSV or JSON.
9. **Conflict (optional).** Use **Simulate a CRM user edit** on a synced record, change the same field at the
   source and rerun. With the `manual` policy the record waits in **Conflicts** for a per-field decision.
10. **Other sources.** `[DEMO] Legacy ERP → CRM` (SQLite, 60 rows: 56 created, 4 quarantined),
    `[DEMO] Contacts API → CRM` (OAuth2, 25 created; incremental reruns read 0), and Webhooks →
    **Send signed test event**.

Everything the demo creates is prefixed `[DEMO]`, flagged `is_demo` and shown with a **DEMO DATA** badge.

## Repository layout

```
packages/integration_core/   Reusable integration library (connectors, mapping, validation, reliability, security)
backend/eip/                 FastAPI app: routers, services, worker, auth, RBAC, audit, metrics
backend/alembic/             Database migrations (schema, RLS policies, grants)
backend/demo_systems/        Simulated CRM + legacy OAuth2 API used by the demo
backend/tests/               API integration, security, conflict and load tests
frontend/                    Next.js operator UI (+ Playwright smoke test)
sample_data/                 Messy CSV and legacy SQLite database for the demo
docs/                        Architecture notes, reuse guides, deployment guide
scripts/                     One-command Windows run/test scripts, Neon setup SQL
```

## Run it locally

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

**Windows / PowerShell: one command instead** (after `scripts\test-all.ps1` has run once to install everything):
```powershell
powershell -ExecutionPolicy Bypass -File scripts\run-app.ps1
```
It starts PostgreSQL/Redis, applies migrations, starts the demo systems, API, worker and web app, and opens the
browser. If a port (3000, 8000, 8100, 5432, 6379) is taken, it uses the next free one and prints the address.
Ctrl+C stops everything; data is kept. Logs are in `var/logs/`.

Configuration lives in `EIP_*` environment variables (see `.env.example`). Outside `EIP_ENVIRONMENT=development`
the API refuses to start unless `EIP_JWT_SECRET` and `EIP_CREDENTIAL_KEYS` are set.

## Deployment (free tier)

The live demo runs on **Vercel** (web app) + **one Render free web service** (API, worker and demo systems in one
process) + **Neon** (PostgreSQL, also used for uploaded files). Redis via Upstash is optional.
Step-by-step guide: [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md). Relevant files: `Dockerfile`, `render.yaml`,
`backend/start-hosted.sh`, `scripts/neon-setup.sql`, `frontend/proxy.ts`.

## Testing

| Suite | Command | Covers |
|---|---|---|
| Lint + code security scan | `make lint` | `ruff` with bugbear, async and bandit security rules |
| Dependency audit | `make audit` | `pip-audit` and `npm audit` |
| Core unit tests | `make test-core` | 177 tests, coverage ≥ 85% enforced (currently 90%): mapping, validation, SSRF, auth, webhooks, retry, idempotency, conflicts, reconciliation, all connectors |
| API integration | `make test-api` | auth, RBAC, tenant isolation, secrets, SSRF, webhooks, full CSV migration, incremental runs, audit |
| Security | `make test-api` | forged/expired/`alg=none` tokens, injection payloads, privilege escalation, upload abuse, CORS, headers, login rate limiting |
| Conflicts | `make test-api` | manual holds, per-field resolution, dismiss, `source_wins`, cross-tenant denial |
| UI smoke | `make test-ui` | every screen, live preview, a job run from the browser (Playwright) |
| Load | `make test-load` | multi-user p95 latency, throttling under bursts, 5,000-row migration with reconciliation and duplicate-free rerun, concurrent jobs |

**Everything in one command** (Windows PowerShell 5.1+ or PowerShell 7, Docker running):
```powershell
powershell -ExecutionPolicy Bypass -File scripts\test-all.ps1
```
It installs dependencies, runs every suite against a freshly started local stack, stops it and prints a
PASS/FAIL summary (logs in `var/test-logs/`). Options: `-KeepRunning`, `-SkipInfra`, `-SkipPlaywrightInstall`.

<details>
<summary><b>Full feature list</b></summary>

- **Connectors:** CSV upload (delimiters, encodings, malformed-row reporting, row references); legacy SQL
  (SQLite: read-only, chunked, cursor/incremental); REST source (API key, OAuth2 client-credentials or refresh
  token, pagination, timeouts, rate limits); REST target (idempotent upserts); signed webhooks; simulated CRM
  target `[DEMO]` with real persistence and simulated 429s and outages.
- **Credentials:** encrypted at rest and bound to tenant and credential, write-only through the API, rotatable,
  shown only as a fingerprint.
- **Mappings:** versioned and immutable with restore; 22 registered transformations, no code execution; visual
  editor with live preview and per-step trace; spec validation.
- **Canonical entities:** field-level rules (email, phone, country/currency codes, ranges, patterns, enums), all
  validated before any write.
- **Sync jobs:** full or incremental; checkpointed, atomically committed, resumable batches; bounded retry with
  exponential backoff, jitter and Retry-After; per-org and per-connector concurrency limits; cancel and rerun;
  states `queued`, `running`, `retry_waiting`, `partially_completed`, `completed`, `failed`, `cancelled`.
- **Exceptions:** quarantine with field-level reasons and reprocessing; dead-letter queue with replay
  eligibility, controlled replay and discard-with-reason; three-way conflict detection with per-field policies.
- **Reconciliation:** generated after every job, verified against the live target, export to CSV
  (formula-injection safe) or JSON.
- **Webhooks:** HMAC-SHA256 signatures, timestamp tolerance, replay protection, event-ID dedup; events use the
  same pipeline as batch jobs.
- **Security:** scrypt password hashing and account lockout; 15-minute JWT access tokens plus rotating refresh
  tokens in an httpOnly cookie with reuse detection; RBAC; PostgreSQL RLS; append-only audit log; SSRF and
  DNS-rebinding protection; redaction; safe error messages with correlation IDs; API rate limiting.
- **Observability:** structured JSON logs, correlation IDs, Prometheus `/metrics` (`eip_http_requests_total`,
  `eip_records_processed_total`, `eip_jobs_finished_total`, `eip_retries_total`, `eip_rate_limited_total`,
  `eip_batch_seconds`, …), `/healthz`, `/readyz`, operational events and connector health checks.
</details>

<details>
<summary><b>API overview</b> (<code>/api/v1</code>, OpenAPI at <code>/api/docs</code>)</summary>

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
</details>

<details>
<summary><b>Build phases</b></summary>

| Phase | Scope |
|---|---|
| 0 | Repository, stack decisions, structure |
| 1 | `integration-core` package skeleton, errors, context, canonical envelope |
| 2 | Security primitives: credentials, encryption, redaction, URL policy |
| 3 | Mapping engine + transform registry; validation framework |
| 4 | Reliability: retry, idempotency, cursors, rate limiting, DLQ, conflicts, reconciliation, pipeline |
| 5 | Connector SDK + CSV, SQLite, REST source/target, webhook, demo target |
| 6 | Database schema, migrations, RLS, immutability triggers |
| 7 | Auth, organizations, RBAC, audit |
| 8 | Connectors, credentials and files API |
| 9 | Mappings, entities, preview API |
| 10 | Task queue, worker, job runner, checkpoints |
| 11 | Quarantine, DLQ, replay, conflicts, reconciliation, webhooks |
| 12 | Demo systems + demo workspace + sample data |
| 13 | Operator web UI (all screens) |
| 14 | Local dev tooling (compose, env, Makefile), demo polish |
| 15 | Documentation, reuse guides, release |
| 16 | Free-tier hosting (Vercel + Render + Neon) |
</details>

## Known limitations

- **Demo chaos settings are global** to the demo-systems service, not per tenant; they only affect the `[DEMO]` CRM.
- **No scheduler** for periodic jobs. Jobs start from the UI, the API or webhooks.
- **OAuth2 authorization-code (browser consent) flow** is not implemented; client-credentials and refresh-token
  grants are.
- **No circuit breaker.** Bounded retries, rate limiting and the DLQ cover outages.
- **File storage** is local disk (development) or PostgreSQL (hosted). An S3 implementation of the `ObjectStore`
  protocol is not included.
- **OpenTelemetry** is not wired directly; `MetricsHook` and lifecycle listeners are the integration points.
- **No CI pipeline.** The API, UI and load suites run against a live local stack. The security suite is automated
  adversarial testing, not a substitute for a professional penetration test.
- **Free hosting:** the demo backend sleeps after ~15 minutes without visitors, so the first request afterwards is
  slow.
