# AGENTS.md: navigation guide

Enterprise Integration & Data Migration Platform (**Project 1**). It provides the reusable package
**`integration-core`**, which **Project 2** (the AI accounts-payable agent, built in a separate repository) consumes.

## Repository structure
```
packages/integration_core/      Reusable, framework-free package (own pyproject, v0.1.1). THE shared core.
  src/integration_core/         connectors/ security/ mapping/ validation/ sync/ observability/ + canonical, context,
                                authz, webhooks, storage, errors, paths
  examples/standalone_pipeline.py   runnable end-to-end example without any framework/DB
backend/                        Project 1 app: FastAPI control plane + worker (consumes the core's public API only)
  eip/main.py                   app factory, middleware, /healthz /readyz /metrics, routers under /api/v1
  eip/routers/                  auth, orgs, connectors(+credentials, files), mappings, jobs, failures, ops, webhooks
  eip/services/                 runner (job execution), queue (PG task queue), credentials, connectors, mappings,
                                reconciliation, webhooks, demo
  eip/models.py, alembic/       SQLAlchemy models; migrations 0001 schema, 0002 RLS/grants/immutability triggers
  eip/worker.py                 background worker (python -m eip.worker)
  demo_systems/app.py           DEMO-only simulated CRM + OAuth2 legacy API (port 8100)
packages/integration_core/tests/ core unit tests · backend/tests/ API integration tests · frontend/tests/ UI smoke test
frontend/                       Next.js 16 + React 19 + Tailwind v4 operator UI (app/(app)/* screens, components/ui)
sample_data/                    messy CSV + legacy SQLite (DEMO data)
docs/architecture/              shared-core docs (below)
scripts/check_reuse_guide.py    executes every example in the Project 2 reuse guide
```

## Architectural boundaries
- `packages/integration_core` must **never** import from `backend`/`eip`/`frontend`. Dependencies: pydantic, httpx, cryptography.
- The backend uses only names listed in `docs/architecture/PACKAGE_API.md`. Do not duplicate core logic in the app.
- **No invoice, approval or payment logic in this repository's core. Never add a payment execution capability to the core.**
- Tenant isolation: every tenant table has an `org_id` and PostgreSQL RLS. Load objects via `get_scoped()` in `eip/deps.py`.
- Secrets live only in the encrypted `credentials` table, never in connector config JSON, API responses or audit details.
- The SSRF dev exception is the exact `host:port` list `EIP_DEV_ALLOWED_HOSTS` (demo systems only). Startup refuses it outside development.

## Key docs
| Doc | Purpose |
|---|---|
| `docs/architecture/PROJECT2_REUSE_GUIDE.md` | **Start here for Project 2**: install, imports, verified examples |
| `docs/architecture/PACKAGE_API.md` | Complete public API (generated from `__all__`) |
| `docs/architecture/PROJECT2_INTEGRATION_MAP.md` | Project 2 requirement → core component → what P2 builds |
| `docs/architecture/SHARED_CORE.md` | Core architecture, pipeline, how Project 1 implements the protocols, ADRs |
| `docs/architecture/COMPATIBILITY_POLICY.md` | Versioning, breaking changes, pinning rules |
| `packages/integration_core/README.md` | Package overview |
| `README.md` | Operator guide, local setup, demo walkthrough, limitations |
| `docs/DEPLOYMENT.md` | Free hosting: Vercel + Render (one service) + Neon + Upstash |

## Commands
```bash
make help                                   # all targets
make infra && make migrate                  # Postgres 16 + Redis (docker compose), apply migrations
make demo-systems / make api / make worker / make web    # ports 8100 / 8000 / (worker) / 3000
python packages/integration_core/examples/standalone_pipeline.py
make test-core                              # core unit tests (no services); must pass after any core change
make test-api / make test-ui                # API integration + Playwright UI tests (need the running stack)
powershell -ExecutionPolicy Bypass -File scripts/test-all.ps1   # every test, start to finish, one command
powershell -ExecutionPolicy Bypass -File scripts/run-app.ps1    # start the whole app (Ctrl+C stops it)
python scripts/check_reuse_guide.py         # must pass after any core change
cd frontend && npx tsc --noEmit && npm run build
```

## For future AI assistant sessions working on Project 2
1. Read `PROJECT2_REUSE_GUIDE.md`, then `PROJECT2_INTEGRATION_MAP.md`. Only consult `PACKAGE_API.md` for signatures.
   You should not need to scan `backend/` or `frontend/`.
2. Depend on the core with a **pinned commit SHA**:
   `integration-core @ git+https://github.com/GaurikMehrotra/enterprise-integration-data-migration-platform.git@<SHA>#subdirectory=packages/integration_core`
   (0.1.1 = `bd79decf4f5aa09a8695fef5e36795eda1cd9441`; 0.1.0 = `c23148c61aff33a4009547b9cee65df643ce299a`). Assert `integration_core.API_VERSION == "1"`.
3. Implement the store protocols (`IdempotencyStore`, `RecordStateStore`, cursor persistence, `AuditSink`,
   `CredentialResolver`, `Authorizer`) in Project 2. Use `backend/eip/services/runner.py`, `services/credentials.py`
   and `audit.py` as SQL reference implementations.
4. Keep the AP domain logic (extraction, matching, approvals, payments) in Project 2. Make core changes upstream, here,
   as a versioned release, following `COMPATIBILITY_POLICY.md`.
