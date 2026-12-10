# Shared Core Architecture

`integration-core` (`packages/integration_core/`) is the reusable foundation. The Project 1 platform
(`backend/`, `frontend/`) is its first consumer. Project 2, the AI accounts-payable application, will be the second.

```
┌──────────────────────────── consuming application (Project 1 today, Project 2 later) ───────────────────────────┐
│  HTTP API / UI          auth, users, orgs, RBAC          persistence (PostgreSQL, RLS)        workers / queue        │
│  domain logic           audit log storage                credential vault storage             scheduling             │
│        │                         │                                 │                                │               │
│        ▼ implements protocols    ▼                                 ▼                                ▼               │
│  DbIdempotencyStore  DbStateStore  DbCredentialResolver  DbAuditSink  PrometheusMetricsHook  RoleMatrixAuthorizer   │
└───────────────┬─────────────────────────────────────────────────────────────────────────────────────────────────────┘
                │ imports only the public API (PACKAGE_API.md)
┌───────────────▼──────────────────────────────── integration-core (no framework, no DB) ─────────────────────────────┐
│ connectors (framework + built-ins) · security (credentials, encryption, redaction, URL policy) · canonical records   │
│ mapping (registered transforms) · validation · sync (pipeline, retry, idempotency, cursors, DLQ, conflicts, recon)   │
│ context (tenant, correlation) · authz hooks · observability (audit/lifecycle/metrics/logging) · webhooks · storage   │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

## Design rules

1. **The dependency direction is one way.** The core never imports from `eip`, `backend`, `frontend` or any app module.
   You can check this with `grep -rn "eip\." packages/integration_core/src` (no matches).
2. **The core has no infrastructure dependencies.** Persistence, queues, caches, HTTP servers and the secrets vault
   all sit behind protocols that the application implements. The runtime dependencies are `pydantic`, `httpx` and
   `cryptography`.
3. **Environment comes in through `ConnectorRuntime`.** Connectors never read settings, environment variables,
   databases or secrets. They receive the tenant context, auth provider, URL policy, object store, metrics hook and
   listeners.
4. **The core is secure by default.**
   - Outbound HTTP goes through `GuardedNetworkBackend`, which validates the resolved IP at connect time and re-validates every redirect hop.
   - Private, loopback and link-local addresses are blocked unless an exact `host:port` pair is in `UrlPolicy.private_allowlist`. This is the only local-development exception, and the app forbids it outside development.
   - Errors expose a `safe_message`. Audit details and lifecycle details are redacted. Credentials are typed `SecretStr` models.
5. **The core is domain-neutral.**
   - Entities are data (`EntitySchema`, `FieldSpec`), not code.
   - There is no customer, invoice, vendor, approval or payment logic.
   - There is no capability that can execute payments.
6. **Records are delivered at least once and processed idempotently.** The pipeline never claims exactly-once
   delivery. Duplicate writes are prevented by:
   - idempotency keys claimed atomically before writing;
   - `Idempotency-Key` headers sent to targets that honour them;
   - record-state content hashes;
   - the application's unique constraints.

## Record lifecycle in `RecordProcessor`

```
RawRecord ──► malformed? ──yes──► quarantined (malformed)
   │
   ▼  MappingEngine.apply (registered transforms, per-field traces)
mapping errors? ──yes──► quarantined (mapping)
   │
   ▼  validators (RuleValidator / Pydantic / JSON Schema) → field-level ValidationIssue
invalid? ──yes──► quarantined (validation)
   │
   ▼  CanonicalRecord(tenant, entity, external_id, provenance, payload, content hash)
older than last synced? ──► stale       same hash as last write? ──► unchanged
   │
   ▼  idempotency claim (tenant, connector, entity, external_id, event_id | content hash)
already claimed? ──► duplicate
   │
   ▼  target.get → resolve_conflicts(baseline, source, target, policy, field policies)
manual policy + real conflict ──► conflict (nothing written)
   │
   ▼  target.upsert(idempotency_key) inside retry_async (backoff + jitter + Retry-After, timeout)
transient exhausted / permanent ──► dead_lettered (ReplayPolicy decides eligibility)
   │
   ▼  created | updated | unchanged | duplicate  + new baseline for RecordStateStore
```

## How Project 1 uses the core

| Core extension point | Project 1 implementation | Location |
|---|---|---|
| `IdempotencyStore` | `DbIdempotencyStore`: `INSERT … ON CONFLICT DO NOTHING` on `idempotency_records`, with a unique key per tenant | `backend/eip/services/runner.py` |
| `RecordStateStore` | `DbStateStore`: `record_states` table, unique per mapping and external id | `backend/eip/services/runner.py` |
| `CursorStore` semantics | Batch `cursor_after` checkpoints plus `source_cursors` high-watermarks, committed atomically with batch results | `backend/eip/services/runner.py` |
| `CredentialResolver` / `EncryptionProvider` | `DbCredentialResolver` + `FernetEncryptionProvider` with associated data `"{org_id}:{cred_id}"`; OAuth2 rotation is persisted through `on_rotate` | `backend/eip/services/credentials.py` |
| `AuditSink` | `DbAuditSink` → append-only `audit_events` (trigger + revoked UPDATE/DELETE) | `backend/eip/audit.py` |
| `MetricsHook` | `PrometheusMetricsHook` → `/metrics` | `backend/eip/metrics.py` |
| `Authorizer` | `RoleMatrixAuthorizer` with the static owner/admin/operator/viewer matrix | `backend/eip/rbac.py` |
| `ObjectStore` | `LocalObjectStore` with tenant-prefixed keys | `backend/eip/services/connectors.py` |
| `UrlPolicy` | `UrlPolicy.with_dev_hosts(EIP_DEV_ALLOWED_HOSTS)`; startup refuses a non-empty list outside development | `backend/eip/services/connectors.py`, `config.py` |
| Lifecycle listeners | `OpEventCollector` → `operational_events` (rate limits, auth refresh, errors) | `backend/eip/services/connectors.py` |
| `ReconciliationLedger` | Report generated after every job and verified against the live target | `backend/eip/services/reconciliation.py` |
| Webhook primitives | `verify_signature` + `parse_event`, with dedup by a unique `(connector_id, event_id)` | `backend/eip/services/webhooks.py` |

Project 1 also adds what the core intentionally lacks:
- users, organizations and memberships;
- JWT and refresh-token rotation;
- PostgreSQL RLS;
- the transactional task queue and worker;
- quarantine, DLQ and conflict tables with their operator workflows;
- the REST API and the web UI.

## Architecture decisions

| Decision | Rationale |
|---|---|
| **PostgreSQL `task_queue` instead of Celery** | Jobs are enqueued in the same transaction as the job row (outbox semantics: no lost or phantom tasks). `FOR UPDATE SKIP LOCKED` + lease expiry give crash recovery. Heartbeats and partial unique dedupe keys avoid running the same task twice. This removes a broker dependency. Redis is used only for API rate limiting, with an in-process fallback. |
| **Batch-level transactional checkpoints** | Results, record states, DLQ/quarantine/conflict rows, stats and the cursor commit together, so a crashed job resumes after the last committed batch without re-writing records. |
| **Static RBAC matrix in code** | Roles are few and security-critical. A reviewed matrix (`backend/eip/rbac.py`) is safer than editable role tables. |
| **RLS as defence in depth** | Every tenant table has `FORCE ROW LEVEL SECURITY` with an `app.current_org` session setting, and the runtime role owns nothing. App-level `org_id` filters remain the primary control. |
| **Credential encryption bound to tenant and credential** | Associated data prevents a ciphertext copied between rows or tenants from decrypting. MultiFernet enables key rotation. |
| **Python 3.12, Pydantic v2, SQLAlchemy 2 async, FastAPI** | As specified. The core needs only Pydantic, httpx and cryptography. |
