# integration-core

Framework-independent integration primitives shared by the **Enterprise Integration & Data Migration Platform**
(Project 1) and future consumers such as an AI accounts-payable application (Project 2).

- **Version:** `0.1.1` (`integration_core.__version__`) · **Public API version:** `1` (`integration_core.API_VERSION`)
- **Python:** 3.12+ · **Runtime deps:** `pydantic>=2`, `httpx`, `cryptography` · **Optional extra:** `jsonschema`
- **No dependency on** FastAPI, SQLAlchemy, Celery, Redis, PostgreSQL or any Project 1 application module.

## What it provides

| Area | Module | Highlights |
|---|---|---|
| Connector framework | `integration_core.connectors` | `ConnectorSpec`, `SourceConnector`/`TargetConnector`, `ConnectorRuntime`, registry + entry points, pagination strategies, `HttpConnectorMixin` (401 refresh, 429/5xx classification) |
| Built-in connectors | `integration_core.connectors.builtin` | CSV file, legacy SQLite (read-only, chunked, cursor), REST source/target (API key, OAuth2, pagination, rate limits), webhook source, demo CRM target |
| Auth & credentials | `integration_core.security` | API key, Basic, OAuth2 client-credentials / refresh-token with rotation callback, `CredentialRef`, Fernet encryption provider with tenant-bound associated data, redaction |
| Network safety | `integration_core.security` | `UrlPolicy` + `GuardedNetworkBackend`: SSRF and DNS-rebinding protection, per-hop redirect checks, explicit exact `host:port` dev allow-list |
| Canonical records | `integration_core.canonical` | `CanonicalRecord` envelope, `ExternalId`, `Provenance`, `EntitySchema` registry, `content_hash` |
| Mapping | `integration_core.mapping` | Declarative `MappingSpec`, registered transform ops only (no `eval`), fingerprints for versioning, per-field traces for preview |
| Validation | `integration_core.validation` | Rule validator, Pydantic-model validator, JSON Schema validator/export, field-level `ValidationIssue` with provenance |
| Reliability | `integration_core.sync` | Idempotency keys + store protocol, batch dedup, cursors, `retry_async` (exponential backoff, jitter, Retry-After), timeouts, token bucket, DLQ + replay eligibility, conflict resolution, reconciliation ledger, `RecordProcessor` pipeline |
| Security & observability | `integration_core.context`, `.authz`, `.observability` | `TenantContext`, correlation IDs, authorization hook with cross-tenant deny, audit events (redacted), lifecycle events, metrics hook, JSON logging |
| Webhooks | `integration_core.webhooks` | HMAC-SHA256 signing/verification (`t=…,v1=…`), timestamp tolerance, replay guard |
| Storage | `integration_core.storage` | `ObjectStore` protocol, tenant-prefixed `LocalObjectStore` |

The package deliberately contains **no** invoice, approval or payment logic and **no unrestricted payment execution
capability**. Consumers implement domain logic in their own application.

## Install

Production consumers pin an immutable commit (or the matching release tag) — never a floating branch:

```bash
# 0.1.1 is commit 154e3df343d2ed2a48a74e5789502cd7d7715ce5 (0.1.0 was 31fb27c110f34d3afe3b59647d86b48de4c17c94)
pip install "integration-core @ git+https://github.com/GaurikMehrotra/enterprise-integration-data-migration-platform.git@154e3df343d2ed2a48a74e5789502cd7d7715ce5#subdirectory=packages/integration_core"
```

Local development of the monorepo installs it editable: `pip install -e "packages/integration_core[jsonschema]"`.
See `docs/architecture/PROJECT2_REUSE_GUIDE.md` and `COMPATIBILITY_POLICY.md`.

## Tests

```bash
pip install -e "packages/integration_core[test]"
python -m pytest packages/integration_core/tests -q      # or: make test-core
```

The unit suite needs no services. It covers mapping and transforms, validation, security (encryption, redaction,
SSRF and redirect rules, auth providers including OAuth2 refresh), webhooks, authorization, storage isolation,
retry and rate limiting, idempotency, conflicts, reconciliation, the record pipeline, and the built-in connectors
(HTTP mocked with `httpx.MockTransport`).

## Release notes

### 0.1.1
Patch release: bug and security fixes found by the new automated test suite. No public API changes; `API_VERSION`
stays `"1"`.
- **Security:** `validate_url` now also refuses literal private, loopback, link-local and metadata IP addresses and
  `localhost` statically, honouring the exact `host:port` dev allow-list. These destinations were already blocked
  at connect time by the guarded transport, so the effective policy is unchanged; they are now refused earlier
  (for example when a connector is saved) and also when a custom `http_client_factory` is used.
- **Fix:** `RestSourceConnector.fetch` raises `PermanentError` when a server returns the same page twice (it
  ignores the paging parameters) instead of reading forever.
- **Fix:** `chunked` / `achunked` raise `ValueError` for `size < 1` instead of silently yielding one-item batches.

### 0.1.0
First release.

## Quick start

`examples/standalone_pipeline.py` runs the full record pipeline (custom target connector, mapping, validation,
retry, idempotency, record state) with in-memory stores and no framework:

```bash
python packages/integration_core/examples/standalone_pipeline.py
```

```python
from integration_core import MappingEngine, MappingSpec, FieldMapping, TransformStep

spec = MappingSpec(source_entity="rows", target_entity="customers", key_field="external_id", id_source="ID",
                   fields=[FieldMapping(target="external_id", source="ID", required=True),
                           FieldMapping(target="email", source="Email",
                                        transforms=[TransformStep(op="trim"), TransformStep(op="lowercase")])])
result = MappingEngine().apply(spec, {"ID": "7", "Email": "  A@B.COM "})
assert result.output == {"external_id": "7", "email": "a@b.com"}
```

## Public API

Import from the top-level package or the documented subpackages listed in `docs/architecture/PACKAGE_API.md`.
Every module defines `__all__`; names starting with `_` and modules not listed there are internal.
