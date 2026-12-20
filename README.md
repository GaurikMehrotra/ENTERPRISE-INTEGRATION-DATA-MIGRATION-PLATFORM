<div align="center">

# Enterprise Integration & Data Migration Platform

**A reliable integration and synchronization platform for moving records between heterogeneous business systems: no silent losses, no duplicates, and an explanation for every record.**

Designed and built by **[Gaurik Mehrotra](https://github.com/GaurikMehrotra)**

[![Live demo](https://img.shields.io/badge/live%20demo-gaurik--eip.vercel.app-000000?logo=vercel)](https://gaurik-eip.vercel.app)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16%20%C2%B7%20RLS-4169E1?logo=postgresql&logoColor=white)
![Next.js 16](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)

[Overview](#overview) · [Screenshots](#screenshots) · [Features](#key-features) · [Architecture](#architecture) ·
[Getting started](#getting-started) · [Demo](#demo-walkthrough) · [Engineering decisions](#reliability-and-engineering-decisions) ·
[Security](#security) · [Limitations](#limitations)

</div>

---

## Overview

Every company that replaces a CRM, merges with another company or retires a legacy ERP has to move its data into the
new system. The data is never clean: some dates are invalid, some customers appear twice, the target API rate-limits
halfway through, and when the job is run again it creates duplicates. Usually nobody can say afterwards which records
actually arrived.

This platform runs those migrations and keeps them in sync afterwards. It reads records from **CSV files, a legacy SQL
database, REST APIs and signed webhooks**. It maps them onto a canonical entity, validates them *before* any write,
and writes them to a target system idempotently. Every source record ends in exactly one explained state:
*created, updated, unchanged, quarantined, dead-lettered, conflicted* or *stale*. Each job finishes with a
reconciliation report that checks those outcomes against the live target.

**What makes it more than an ETL script:**

- **Failures are managed, not just logged.** Each failure is stored as data that an operator can inspect, fix,
  replay or discard.
- **Reruns are safe.** Idempotency keys and content hashes make reprocessing a no-op instead of a duplicate.
- **Concurrent edits are detected.** A three-way comparison flags target records that someone changed by hand, so
  the platform never silently overwrites them.
- **It is multi-tenant.** PostgreSQL row-level security is enforced in the database, not just in application code.

**Intended users:** integration and data-migration engineers, Forward Deployed Engineers onboarding a customer's
data, and operations teams that need to see what a sync did and why.

> **Try it:** open [gaurik-eip.vercel.app](https://gaurik-eip.vercel.app), register, and tick
> **"Load the demo workspace"**. The backend runs on a free instance that sleeps when idle, so the first request can
> take up to a minute.

## Screenshots

These are real screenshots of the application running locally on its built-in demo workspace. All data is
synthetic and labelled `[DEMO]`.

| Operations dashboard | Field mapping with live preview |
|---|---|
| <img src="docs/assets/screenshots/dashboard-overview.png" alt="Operations dashboard showing records synced, open quarantine, rate-limit events, retries, record outcomes per day and recent jobs" width="100%"> | <img src="docs/assets/screenshots/mapping-editor-live-preview.png" alt="Mapping editor with per-field transforms and a live preview comparing original and transformed source values" width="100%"> |

| Sync job detail | Quarantine with field-level reasons |
|---|---|
| <img src="docs/assets/screenshots/sync-job-detail.png" alt="Job detail for the messy CSV run: 32 read, 19 created, 1 updated, 1 unchanged, 9 quarantined, 2 dead-lettered, 8 retries, 3 rate-limited" width="100%"> | <img src="docs/assets/screenshots/quarantine-field-level-reasons.png" alt="Quarantine list with categories (mapping, validation, malformed) and per-field reasons such as an invalid email or an impossible date" width="100%"> |

<p align="center">
  <img src="docs/assets/screenshots/reconciliation-report.png" alt="Balanced reconciliation report: 32 source records, 32 accounted for, 21 target records checked and matched, no discrepancies" width="80%">
  <br><sub>Reconciliation report: every source record is accounted for, and the records written are re-read from the target and compared.</sub>
</p>

## The problem

Here is a typical case. A company moves its customers from a spreadsheet export and an old ERP into a new CRM.

| What goes wrong | Typical result | What the platform does |
|---|---|---|
| **Schema mismatches**: `first_name` + `last_name` vs `full_name`, `"Yes"` vs `true`, `15/02/2023` vs ISO dates | Hand-written conversion code in every script | A declarative, versioned mapping built from 22 registered transforms (no code execution), with a live preview |
| **Dirty data**: invalid emails, impossible dates, unknown countries, missing columns | Bad rows reach the target, or the whole job crashes | Records are validated against a canonical entity *before* writing. Bad rows go to **quarantine** with per-field reasons |
| **Duplicate records**: the same customer appears twice, or the job is run again | Duplicates in the target | Idempotency keys (database unique constraint), `Idempotency-Key` headers and content hashes. A rerun reports *unchanged* |
| **Inconsistent data**: someone edited the record in the CRM | The sync silently overwrites their change | Three-way **conflict detection** with `source_wins`, `target_wins`, `newest_wins`, `manual` and per-field policies |
| **Rate limits and outages**: HTTP `429` and `503` halfway through | Partial loads that are hard to resume | Bounded retries with exponential backoff, jitter and `Retry-After`. Records that still fail go to a **dead-letter queue** and can be replayed |
| **Silent errors** | "It said success, but 40 records are missing" | Every record gets a stored outcome, and the job ends `partially_completed` when anything needs attention |
| **Manual reconciliation** | Comparing spreadsheets row by row | A reconciliation report after each job, checked against the live target and exportable as CSV or JSON |

## Key features

Every item below is implemented in this repository and exercised by the test suites or the demo.
Simulated parts are marked as such.

**Connectors and ingestion**
- **CSV upload:** handles delimiters, encodings and malformed rows, and keeps a row reference for every record.
- **Legacy SQL source:** SQLite, opened read-only, read in chunks, with a cursor for incremental runs.
- **REST source:** API key or OAuth2 *client-credentials / refresh-token* grants, pagination, timeouts and
  rate-limit handling.
- **REST target:** idempotent upserts.
- **Signed inbound webhooks:** events go through the same pipeline as batch jobs.
- **Connector health checks and connection tests.**
- **Simulated systems:** the demo CRM target and the "legacy contacts API" are *simulated services* shipped in
  `backend/demo_systems/`. They store data for real and can inject 429s and outages on purpose. No third-party SaaS
  integration (Salesforce, HubSpot, etc.) is included.

**Mapping and validation**
- Versioned, immutable mappings with history and restore.
- 22 registered transformations (trim, case, concat, `map_values`, `to_date`, `to_decimal`, `to_boolean`, …). Mappings
  are data, never code.
- Live preview on real source records, with original vs transformed values and a per-step trace.
- Canonical entity schemas with field-level rules: email, phone, ISO country and currency codes, ranges, patterns
  and enums.

**Synchronization engine**
- **Job modes:** full and incremental (cursor-based) jobs.
- **Checkpointed batches:** each batch commits atomically, so jobs can resume.
- **PostgreSQL-backed task queue and worker:** no separate message broker is needed.
- **Concurrency limits:** per organization and per connector, with cancel and rerun.
- **Job states:** `queued`, `running`, `retry_waiting`, `partially_completed`, `completed`, `failed`, `cancelled`.

**Exception handling**
- **Quarantine:** stores the reason for each rejected record, which can be reprocessed with a corrected mapping
  version or discarded with a stated reason.
- **Dead-letter queue:** each entry has a replay-eligibility decision and supports controlled replay.
- **Conflict inbox:** decisions can be made field by field.

**Operations and governance**
- **Reconciliation:** a report per job, verified against the target and exportable as CSV (formula-injection safe)
  or JSON.
- **Multi-tenancy:** organizations, with PostgreSQL row-level security.
- **RBAC** with four roles: `owner`, `admin`, `operator` and `viewer`.
- **Audit history:** an append-only audit log, enforced by database triggers.
- **Observability:** structured JSON logs with correlation IDs, Prometheus `/metrics`, `/healthz` and `/readyz`.
- **Operator UI:** 25+ screens, including a guided demo.

**Reusable core:** [`packages/integration_core/`](packages/integration_core/README.md) is a framework-free Python
library (`integration-core` 0.1.1) with the connectors, mapping, validation, reliability and security primitives.
The web platform is built on top of it, and it can be used on its own.

## Architecture

```mermaid
flowchart TB
    user["Operator (browser)"] --> web["Next.js operator UI<br/>React 19 · TypeScript"]
    web -- "/api/* server-side proxy" --> api
    ext["External system"] -- "signed webhook<br/>(HMAC verified)" --> api

    subgraph backend["Python backend"]
        direction TB
        api["FastAPI control plane<br/>JWT auth · RBAC · tenant binding · audit"]
        worker["Worker<br/>claims tasks · runs jobs in batches"]
        core["integration-core library<br/>map · validate · idempotency · retry<br/>conflicts · reconciliation · SSRF guard"]
        worker --> core
    end

    subgraph pg["PostgreSQL 16 · row-level security"]
        direction LR
        queue[("task_queue")]
        domain[("jobs · record results · mappings<br/>quarantine · DLQ · conflicts · audit")]
    end

    api -- "job row + task<br/>in one transaction" --> pg
    queue -- "claim with FOR UPDATE SKIP LOCKED<br/>lease + heartbeat" --> worker
    worker -- "batch outcomes + checkpoint<br/>committed atomically" --> domain
    api -. "rate-limit counters (optional)" .-> redis[("Redis")]

    core -- "read" --> src["Sources<br/>CSV upload · legacy SQLite · REST API (OAuth2)"]
    core -- "idempotent upsert<br/>retry · Retry-After" --> tgt["Target system<br/>(simulated CRM in the demo)"]
```

| Layer | Responsibility |
|---|---|
| **Operator UI** (`frontend/`) | A Next.js App Router application. All `/api/*` calls go through a server-side proxy (`frontend/proxy.ts`). In the hosted demo, that proxy also forwards the visitor IP, authenticated by a shared secret. |
| **Control plane** (`backend/eip/`) | FastAPI routers for auth, organizations, connectors, credentials, mappings, jobs, failures, operations and webhooks. It resolves the tenant from `X-Org-Id`, checks membership and RBAC, and binds the tenant to the database session so RLS applies. |
| **Task queue** (`backend/eip/services/queue.py`) | A PostgreSQL table used as a transactional outbox. Tasks are enqueued in the same transaction as the job row, claimed with `FOR UPDATE SKIP LOCKED`, and protected by leases and heartbeats. **There is no Celery and no broker.** Redis is used only for API rate-limit counters, and the API falls back to in-process limits if Redis is unavailable. |
| **Worker** (`backend/eip/worker.py`, `services/runner.py`) | Claims tasks and runs jobs batch by batch through `integration-core`. Each batch's results and checkpoint are committed atomically. It enforces concurrency limits and writes record outcomes, quarantine, DLQ and conflicts. |
| **Integration core** (`packages/integration_core/`) | Connector SDK and built-in connectors, mapping engine, validators, retry and idempotency, conflict resolution, reconciliation ledger, credential encryption, redaction and the URL (SSRF) policy. |
| **Database** (`backend/alembic/`) | 24 tables. Migration `0002` adds row-level security policies, a restricted runtime role (`eip_app`, no `BYPASSRLS`) and immutability triggers on the audit log and on mapping versions. |
| **Demo systems** (`backend/demo_systems/`) | A simulated CRM and a legacy OAuth2 API, used only by the demo. Locally they run as a separate service on port 8100. |

**Hosted demo topology:** Vercel (web) → a single Render free web service that runs the API, the worker and the
demo systems in one process → Neon PostgreSQL, which also stores uploaded files. See
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Technology stack

| Category | Technology | Role in this project |
|---|---|---|
| **Frontend** | Next.js 16, React 19, TypeScript | Operator UI (App Router) and the `/api` proxy |
|  | Tailwind CSS 4, Recharts, lucide-react | Styling, dashboard charts, icons |
| **Backend** | Python 3.12, FastAPI, Uvicorn | REST API under `/api/v1`, with OpenAPI docs at `/api/docs` |
|  | Pydantic v2, pydantic-settings | Request and response models, `EIP_*` configuration |
|  | SQLAlchemy 2 (async), asyncpg | Data access from the API and the worker |
|  | httpx | Outbound HTTP for connectors, behind the SSRF guard |
| **Database** | PostgreSQL 16, Alembic | System of record, row-level security, immutability triggers, migrations |
| **Background processing** | PostgreSQL task queue + asyncio worker | Durable job execution with leases and checkpoints |
| **Rate limiting** | Redis 7 (optional) | Fixed-window API and login rate limits, with an in-process fallback |
| **Security** | `cryptography` (Fernet), PyJWT (HS256), `hashlib.scrypt` | Credential encryption, access tokens, password hashing |
| **Observability** | `prometheus-client`, structured JSON logging | Metrics and correlation-ID-tagged logs |
| **Testing** | pytest, pytest-cov, Playwright, a custom load test, ruff (with bugbear and bandit rules), pip-audit, npm audit | Unit, integration, security, UI, load, lint and dependency checks |
| **Infrastructure** | Docker Compose (local PostgreSQL + Redis), Dockerfile, `render.yaml` | Local development and hosted backend |
| **Deployment** | Vercel, Render, Neon | Free-tier live demo |

## How it works

```mermaid
flowchart TD
    A["1 · Configure source and target connectors<br/>credentials encrypted, URLs SSRF-checked"] --> B["2 · Define field mappings<br/>versioned, transforms only"]
    B --> C["3 · Preview on live sample<br/>original vs transformed, validation errors"]
    C --> D["4 · Start a job<br/>job row + queue task in one transaction"]
    D --> E["5 · Worker reads a batch<br/>map → validate → dedupe → conflict check"]
    E -->|valid| F["6 · Write to target<br/>idempotent, rate-limit aware"]
    E -->|invalid| G["7 · Quarantine<br/>field-level reasons"]
    F -->|"transient failure,<br/>retries exhausted"| H["8 · Dead-letter queue<br/>replay when eligible"]
    F --> I["Batch outcomes + checkpoint<br/>committed atomically"]
    G --> I
    H --> I
    I --> J["9 · Reconciliation report<br/>verified against the target"]
```

1. **Configure** a source (CSV upload, SQLite, REST, webhook) and a target. Secrets are write-only and are shown
   only as a fingerprint.
2. **Map** source fields to a canonical entity with registered transforms. Saving creates a new immutable version.
3. **Preview** the mapping on real source records. Nothing is written.
4. **Start a job** from the UI, the API, a rerun or a replay. Webhook events trigger processing too.
5. **Process:** each record is mapped and validated, checked against stored state for duplicates and conflicts,
   and then written.
6. **Synchronize:** valid records are upserted into the target with retries, honouring `Retry-After`.
7. **Quarantine** rejected records with per-field reasons. They are never sent to the target.
8. **Retry and replay:** transient failures are retried within bounds. Records that still fail are dead-lettered and
   can be replayed once the cause is fixed.
9. **Reconcile:** account for every source record and re-read the written records from the target to confirm them.

## Getting started

**Prerequisites:** Python 3.12, Node.js 20+, and Docker (or a local PostgreSQL 16 and Redis 7), plus `make`.

```bash
git clone https://github.com/GaurikMehrotra/enterprise-integration-data-migration-platform.git
cd enterprise-integration-data-migration-platform
```

```bash
make setup     # .venv with integration-core + backend (editable), then npm install in frontend/
make infra     # docker compose: postgres:16 (owner role eip + runtime role eip_app) and redis:7
make migrate   # alembic upgrade head: schema, RLS policies, grants, triggers
```

Then start each process in its own terminal:

```bash
make demo-systems   # simulated CRM + legacy OAuth2 API on :8100 (demo only)
```

```bash
make api            # FastAPI on :8000 (OpenAPI docs at http://localhost:8000/api/docs)
```

```bash
make worker         # background worker (PostgreSQL task queue)
```

```bash
make web            # Next.js on :3000
```

Open **http://localhost:3000**, register an account, and create an organization with **"Load the demo workspace"**
ticked. There are no shared demo credentials: every user registers their own account, and whoever creates an
organization becomes its owner.

**Configuration.** Settings are `EIP_*` environment variables, and the defaults suit local development. See
[`.env.example`](.env.example) for the full list. The connection strings in it are for local development only. Unless
`EIP_ENVIRONMENT` is `development`, `local` or `demo`, the API refuses to start without `EIP_JWT_SECRET` and
`EIP_CREDENTIAL_KEYS`. Set both explicitly for any shared or hosted deployment. To generate a credential key:

```bash
.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

**Windows.** `scripts\test-all.ps1` installs everything and runs every test suite. After that, `scripts\run-app.ps1`
starts the whole stack with one command:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run-app.ps1
```

## Demo walkthrough

The demo workspace contains a deliberately messy CSV (32 rows), a legacy SQLite ERP (60 rows), an OAuth2 contacts
API (25 contacts), a signed webhook source and a simulated CRM target. By default the simulated CRM rate-limits every
7th write with `429` and `Retry-After: 1`. The numbers below come from running the demo end to end against a local
stack.

| Step | Action | Observed result |
|---|---|---|
| 1 | Inspect `[DEMO] Messy customer CSV` | 32 rows, including invalid emails, an impossible date (`31-31-2023`), a negative value, an unknown country, a non-boolean flag, a malformed row and a missing ID |
| 2 | Open `[DEMO] CSV customers → CRM` and click **Preview on live sample** | Original vs transformed values and per-record validation errors. Nothing is written |
| 3 | In **Demo guide**, start the simulated outage | "Flaky" records now get HTTP `503` from the CRM |
| 4 | Run the job | `partially_completed`: **19 created, 1 updated, 1 unchanged, 9 quarantined, 2 dead-lettered**. 8 retries and 3 rate-limited responses honoured |
| 5 | Open **Quarantine** | 9 records with field-level reasons. They were never sent to the CRM |
| 6 | End the outage and replay the 2 dead letters (one transient, one rate-limited) | Replay job `completed`: **2 created** |
| 7 | Rerun the original job | **0 created, 22 unchanged, 1 stale**: no duplicates |
| 8 | Open the reconciliation report | **Balanced**: 32 source records accounted for, 21 written records re-read and matched in the CRM. Export as CSV or JSON |
| 9 | Run `[DEMO] Legacy ERP → CRM` | 56 created, 4 quarantined (empty email) |
| 10 | Run `[DEMO] Contacts API → CRM` (OAuth2), then incremental runs | 25 created. After the first incremental run sets the cursor, the next incremental run reads 0 records |

Optional: use **Simulate a CRM user edit** on a synced record, change the same field at the source, and rerun. With the
`manual` policy the record waits in **Conflicts** for a per-field decision. Webhooks → **Send signed test event**
pushes an HMAC-signed event through the same pipeline.

Everything the demo creates is prefixed `[DEMO]`, flagged `is_demo` in the database and shown with a **DEMO DATA**
badge.

## Reliability and engineering decisions

**A PostgreSQL task queue instead of Celery.** Creating a job and enqueuing its task happen in the *same database
transaction* (a transactional outbox). That rules out "job saved but task lost" and "task queued for a job that rolled
back". Workers claim tasks with `FOR UPDATE SKIP LOCKED` and hold a lease that they renew with heartbeats. If a worker
crashes, its lease expires and another worker picks the task up. The trade-off is throughput: one PostgreSQL table is
not Kafka. It is enough for migration workloads, and it removes a whole class of dual-write bugs and a piece of
infrastructure.

**At-least-once delivery with idempotent processing.** The platform does not claim exactly-once delivery. A task may
run twice, so every write is made safe to repeat:
- a database unique constraint on idempotency keys;
- `Idempotency-Key` headers to the target;
- content hashes, so an unchanged record is skipped and reported as *unchanged*.

**Checkpoint persistence.** Each batch's record outcomes and the job checkpoint are committed together. A restarted
job resumes after the last completed batch instead of starting over or skipping records.

**Bounded retries.** Retries use exponential backoff with full jitter, a maximum delay, a maximum attempt count
(4 by default) and respect for `Retry-After`. Errors are classified first: validation and other permanent errors are
never retried, while transient and rate-limit errors are retried. When attempts run out, the record goes to the DLQ
with an explicit replay-eligibility decision.

**Record-level error handling.** One bad row never fails a batch. Each record ends with its own outcome and reason, and
the job is marked `partially_completed` when anything needs attention, so problems cannot hide behind a green status.

**Stale and conflicting updates.** Stored per-record state (the last synced hash and timestamps) makes it possible to
detect an older source revision (*stale*) and a target that changed since the last sync (*conflict*). Each case is
then handled by the mapping's conflict policy.

**Tenant isolation in the database.** The API connects as `eip_app`, a role that owns no tables and cannot bypass
RLS. Each request binds the tenant to its session, so a query that forgets a `WHERE org_id = …` still cannot return
another tenant's rows.

**Auditability.** Security-relevant and operator actions are written to the audit log in the same transaction as the
change, and a database trigger rejects updates and deletes on it. Mapping versions are immutable, so a past job always references the exact
mapping it ran with.

## Security

These are the mechanisms implemented in the code and exercised by the security test suite. This is a portfolio
project, and it has not had an independent security audit or penetration test.

- **Authentication:** passwords are hashed with scrypt, and accounts are locked out after repeated failures. Access
  tokens are JWTs valid for 15 minutes. Refresh tokens are kept in an httpOnly cookie, rotated on every use, and reuse
  is detected. Forged, expired and `alg=none` tokens are rejected (tested).
- **Authorization:** a role-to-permission matrix (`owner`, `admin`, `operator`, `viewer`) is checked on every endpoint.
  Privilege-escalation attempts are tested.
- **Tenant isolation:** PostgreSQL row-level security uses a non-bypass runtime role. Cross-tenant read, replay and
  export attempts are tested.
- **Credential protection:** connector secrets are Fernet-encrypted at rest, bound to their tenant and credential,
  write-only through the API, rotatable, and displayed only as a fingerprint. Key rotation uses a list of keys,
  newest first.
- **Secret redaction:** secret-like fields are redacted in structured logs, audit details, stored webhook headers and
  record payloads returned by the API. Errors return a safe message plus a correlation ID.
- **SSRF protection:** every outbound URL is checked against private, loopback, link-local and metadata ranges. This
  includes DNS-rebinding checks and a re-check on every redirect hop. The only exception is a list of exact `host:port`
  pairs for the local demo systems.
- **Webhook verification:** HMAC-SHA256 signatures over the timestamp and body, with timestamp tolerance, replay
  protection and event-ID deduplication.
- **Abuse limits:** API and login rate limiting, upload size limits, CSV export protected against formula injection,
  CORS and security headers.

## Limitations

These are real gaps, listed on purpose:

- **No scheduler.** Jobs start from the UI, the API, reruns, replays or webhooks. There are no recurring or cron syncs.
- **No OAuth2 authorization-code (browser consent) flow** for connectors. Only the client-credentials and
  refresh-token grants are implemented.
- **No circuit breaker.** Outages are handled with bounded retries, rate limiting and the DLQ.
- **No distributed tracing.** OpenTelemetry is not wired in. Correlation IDs, metrics and lifecycle hooks are the
  extension points.
- **No S3 storage.** Uploaded files are stored on local disk in development or in PostgreSQL when hosted. An S3
  implementation of the `ObjectStore` protocol is not included.
- **No CI pipeline.** The tests run locally. The API, UI and load suites need a running stack.
- **The connectors are generic.** The REST, SQLite and CSV connectors and the simulated CRM show the patterns. There
  are no vendor-specific SaaS connectors.
- **Demo chaos settings are global.** The simulated CRM's outage and rate-limit settings apply to the whole demo
  service, not to one tenant.
- **Free-tier hosting.** The live demo's backend sleeps after about 15 minutes idle, so the first request after that
  is slow.

## Testing

| Suite | Command | Scope |
|---|---|---|
| Core unit tests | `make test-core` | 177 tests, coverage gate 85% (currently about 90%): mapping, validation, SSRF, webhooks, retry, idempotency, conflicts, reconciliation, connectors |
| API integration, security, conflicts | `make test-api` | 46 tests against a running stack: auth, RBAC, tenant isolation, secrets, SSRF, webhooks, full CSV migration, token attacks, injection payloads, upload abuse |
| UI smoke | `make test-ui` | Playwright: every screen renders, live preview works, and a job runs from the browser |
| Load | `make test-load` | Multi-user latency, throttling under bursts, a 5,000-row migration with reconciliation and a duplicate-free rerun |
| Lint and code security | `make lint` | ruff with bugbear, async and bandit rules |
| Dependency audit | `make audit` | `pip-audit` and `npm audit` |

## Repository layout

```text
packages/integration_core/   Reusable integration library (connectors, mapping, validation, reliability, security)
backend/eip/                 FastAPI app: routers, services, worker, auth, RBAC, audit, metrics
backend/alembic/             Migrations: schema, RLS policies and grants, file storage
backend/demo_systems/        Simulated CRM + legacy OAuth2 API (demo only)
backend/tests/               API integration, security, conflict and load tests
frontend/                    Next.js operator UI and Playwright smoke test
sample_data/                 Synthetic messy CSV and legacy SQLite database
docs/                        Deployment guide, architecture notes, screenshots
scripts/                     Windows run/test scripts, Neon setup SQL
```

More documentation:
- [Deployment guide](docs/DEPLOYMENT.md)
- [Shared core design](docs/architecture/SHARED_CORE.md)
- [Package API](docs/architecture/PACKAGE_API.md)
- [Compatibility policy](docs/architecture/COMPATIBILITY_POLICY.md)
- [integration-core README](packages/integration_core/README.md)

## Roadmap

**Implemented:** everything in [Key features](#key-features). That includes the connectors, versioned mappings with
live preview, the checkpointed PostgreSQL-queued job engine, quarantine, DLQ and replay, conflict detection,
reconciliation, RLS multi-tenancy, RBAC, audit, the operator UI and a free-tier deployment.

**Planned improvements**
- A CI pipeline that runs lint, the core tests and the API suite against service containers.
- Scheduled and recurring syncs.
- An OAuth2 authorization-code flow for connector setup.
- An S3-compatible `ObjectStore` implementation.
- Per-tenant settings for the demo chaos simulation.

**Longer-term possibilities**
- Circuit breakers per target connector.
- OpenTelemetry tracing across the API, worker and connectors.
- Vendor connectors (for example a CRM or ERP SaaS API) built on the connector SDK.
- Change-data-capture sources.

## Author

**Gaurik Mehrotra**: project author and developer.
GitHub: [@GaurikMehrotra](https://github.com/GaurikMehrotra)

## License and contributions

This repository does not include a license file yet, so no open-source license is granted. All rights are reserved
by the author. You are welcome to read the code and try the live demo. For reuse beyond that, please contact the
author through GitHub. Issues and suggestions are welcome.
