# Project 2 Reuse Guide: consuming `integration-core`

This guide is for whoever builds **Project 2, the AI-assisted Invoice-to-Payment Operations Agent**, including a
future AI assistant session. It is meant to be enough on its own, together with `AGENTS.md`, `PACKAGE_API.md` and
`packages/integration_core/README.md`. You should not need to read the rest of Project 1.

Every Python example below is executed by `scripts/check_reuse_guide.py`. Run that script after changing the core
to keep this guide accurate.

---

## 1. Exact package location

| Item | Value |
|---|---|
| Repository | `https://github.com/GaurikMehrotra/enterprise-integration-data-migration-platform` |
| Package directory | `packages/integration_core/` |
| Source root | `packages/integration_core/src/integration_core/` |
| Distribution name | `integration-core` (import name `integration_core`) |
| Version | `0.1.1` · public API version `1` |
| Pinned commit for 0.1.1 | `bd79decf4f5aa09a8695fef5e36795eda1cd9441` (0.1.0 was `c23148c61aff33a4009547b9cee65df643ce299a`) |
| Release tag | `integration-core-v0.1.1` (planned; to be created on the commit above) |
| Runnable example | `packages/integration_core/examples/standalone_pipeline.py` |

## 2. Installation method

**Production / CI:** pin an immutable commit SHA. Never use a branch name. Version 0.1.1 is commit `bd79decf4f5aa09a8695fef5e36795eda1cd9441`:

```text
# requirements.txt / pyproject dependency (PEP 508); general form: …@COMMIT_SHA#subdirectory=packages/integration_core
integration-core @ git+https://github.com/GaurikMehrotra/enterprise-integration-data-migration-platform.git@bd79decf4f5aa09a8695fef5e36795eda1cd9441#subdirectory=packages/integration_core
```

```bash
pip install "integration-core @ git+https://github.com/GaurikMehrotra/enterprise-integration-data-migration-platform.git@bd79decf4f5aa09a8695fef5e36795eda1cd9441#subdirectory=packages/integration_core"
# for later releases: git ls-remote https://github.com/GaurikMehrotra/enterprise-integration-data-migration-platform.git refs/tags/integration-core-vX.Y.Z → pin the SHA it returns
```

Add the extra for JSON Schema validation: `integration-core[jsonschema] @ git+…`.

**Local co-development:** clone both repositories side by side and run `pip install -e ../enterprise-integration-data-migration-platform/packages/integration_core`.
Never copy core source files into Project 2.

At startup, guard against an incompatible version:

```python
import integration_core
assert integration_core.API_VERSION == "1", "integration-core API version mismatch"
print("integration-core", integration_core.__version__)
```

## 3. Public modules and interfaces

| Module | Use it for |
|---|---|
| `integration_core` | The most-used names, re-exported at the top level |
| `integration_core.connectors` | Connector SDK: specs, base classes, runtime, registry, pagination, `HttpConnectorMixin` |
| `integration_core.connectors.builtin` | Ready connectors: CSV, SQLite (legacy SQL), REST source/target, webhook source, demo CRM |
| `integration_core.security` | Credentials, auth providers, encryption, redaction, SSRF-safe HTTP |
| `integration_core.canonical` | `CanonicalRecord` envelope, `ExternalId`, `Provenance`, `EntitySchema`, hashing |
| `integration_core.mapping` | `MappingSpec`, `MappingEngine`, transform registry |
| `integration_core.validation` | Rule, Pydantic and JSON Schema validators, `ValidationIssue` |
| `integration_core.sync` | `RecordProcessor`, retry, idempotency, cursors, rate limiting, DLQ/replay, conflicts, reconciliation |
| `integration_core.context` / `.authz` | Tenant context, correlation IDs, authorization hook |
| `integration_core.observability` | Audit events and sinks, lifecycle events, metrics hook, JSON logging |
| `integration_core.webhooks` | HMAC signing and verification, event parsing, replay guard |
| `integration_core.storage` | Object store protocol and local implementation |

The full list of names is in `PACKAGE_API.md`. Anything not listed there is internal.

## 4. Exact import paths

```python
from integration_core import (
    API_VERSION, TenantContext, tenant_scope, new_correlation_id,
    ConnectorRuntime, ConnectorRegistry, SourceConnector, TargetConnector, ConnectorSpec, ConnectorKind, Capability,
    RawRecord, SourcePage, TargetRecord, WriteResult, Cursor,
    CanonicalRecord, ExternalId, Provenance, EntitySchema, content_hash,
    MappingSpec, FieldMapping, TransformStep, MappingEngine,
    FieldSpec, Rule, RuleValidator, ValidationIssue,
    RecordProcessor, PipelineConfig, RecordOutcome, RecordState, RetryPolicy, ReplayPolicy, ConflictPolicy,
    make_idempotency_key, retry_async, ReconciliationLedger,
    IntegrationError, TransientError, PermanentError, RateLimitedError, ErrorCategory, classify_exception,
)
from integration_core.connectors import default_connector_registry, register_connector, HttpConnectorMixin
from integration_core.connectors.builtin import RestSourceConnector, RestTargetConnector, SqliteSourceConnector
from integration_core.security import (
    UrlPolicy, build_guarded_client, validate_url, ApiKeyCredential, OAuth2ClientCredentials, CredentialRef,
    parse_credential, build_auth_provider, FernetEncryptionProvider, dump_credential_secret, redact,
)
from integration_core.validation import PydanticModelValidator, CompositeValidator
from integration_core.sync import InMemoryIdempotencyStore, DeadLetter, TokenBucket
from integration_core.observability import AuditEvent, InMemoryAuditSink, InMemoryMetrics
from integration_core.webhooks import sign_payload, verify_signature, parse_event
```

## 5. Connector configuration examples

Connector configs are plain, non-secret dicts validated by each connector's Pydantic `config_model`. Secrets never
go into configs. Configs reference a credential, and the app resolves it into an `AuthProvider` on the runtime.

```python
import integration_core.connectors.builtin  # registers the built-in connector types
from integration_core.connectors import default_connector_registry as registry

erp_api_config = registry.validate_config("rest_api_source", {
    "base_url": "https://erp.example.com/api",
    "endpoints": [{"entity": "suppliers", "path": "/v2/suppliers", "records_path": "data",
                   "id_field": "supplierId", "updated_at_field": "lastModified",
                   "incremental_param": "modifiedSince"}],
    "pagination": {"type": "token", "token_param": "cursor", "next_token_path": "next"},
    "page_size": 200, "timeout_seconds": 20, "rate_limit_per_second": 5,
})
finance_target_config = registry.validate_config("rest_api_target", {
    "base_url": "https://finance.example.com/api",
    "entities": [{"entity": "suppliers", "path": "/suppliers", "upsert_method": "PUT_BY_KEY"}],  # PUT /suppliers/<key>
    "idempotency_header": "Idempotency-Key",
})
print(sorted(s.type for s in registry.specs()))
```

A custom connector for a finance system is a subclass registered in a registry. To make it discoverable as a
plugin, also declare an entry point in group `integration_core.connectors`:

```python
from typing import Any
from pydantic import BaseModel
from integration_core import (Capability, ConnectorKind, ConnectorRegistry, ConnectorRuntime, ConnectorSpec,
                              SourceConnector, RawRecord, SourcePage, TenantContext)

class LedgerConfig(BaseModel):
    company_code: str

class LedgerSupplierSource(SourceConnector):
    spec = ConnectorSpec(type="ledger_suppliers", display_name="Ledger suppliers", kind=ConnectorKind.SOURCE,
                         config_model=LedgerConfig, capabilities=frozenset({Capability.READ}))

    async def list_entities(self):
        return []

    async def fetch(self, entity, cursor, batch_size):
        # A real connector calls the API via self.runtime.make_http_client(...) using self.runtime.auth
        rows = [{"id": "S-1", "name": "Acme"}]
        yield SourcePage(records=[RawRecord(external_id=r["id"], data=r, source_ref=f"ledger:{r['id']}") for r in rows],
                         cursor=None, has_more=False)

p2_registry = ConnectorRegistry()
p2_registry.register(LedgerSupplierSource)
ledger = p2_registry.create("ledger_suppliers", {"company_code": "1000"},
                            ConnectorRuntime(tenant=TenantContext(tenant_id="org-1")))
```

```toml
# Project 2 pyproject.toml (optional plugin discovery)
[project.entry-points."integration_core.connectors"]
ledger_suppliers = "p2.connectors.ledger:LedgerSupplierSource"
```

## 6. API-key and OAuth2 credential integration

Credentials are typed secret models (`SecretStr`). Store them encrypted, bound to tenant and credential. Resolve
them only at connection time, and never log or return them.

```python
from integration_core.security import (ApiKeyCredential, OAuth2ClientCredentials, CredentialRef,
                                       FernetEncryptionProvider, dump_credential_secret, parse_credential,
                                       build_auth_provider, build_guarded_client, UrlPolicy, redact)
import json

api_key = ApiKeyCredential(api_key="sk_live_example", header_name="X-API-Key")
oauth = OAuth2ClientCredentials(token_url="https://login.example.com/oauth/token",
                                client_id="p2-client", client_secret="s3cret", scope="suppliers.read")

# Encrypt at rest. The associated data binds the ciphertext to tenant + credential row.
enc = FernetEncryptionProvider([FernetEncryptionProvider.generate_key()])  # production: keys from your KMS/secret store
ad = b"org-1:cred-42"
blob = enc.encrypt(json.dumps(dump_credential_secret(oauth)).encode(), associated_data=ad)
restored = parse_credential(json.loads(enc.decrypt(blob, associated_data=ad)))
assert restored.client_secret.get_secret_value() == "s3cret"
print(redact({"client_secret": "s3cret", "client_id": "p2-client"}))   # {'client_secret': '***REDACTED***', ...}

# Build auth providers for a connector runtime (OAuth2 fetches/refreshes tokens lazily, on first request).
policy = UrlPolicy()                                   # production: no private-address exceptions
client = build_guarded_client(policy, timeout=10)
async def persist_rotated(ref, new_secret):            # called when a provider rotates tokens
    ...                                                # re-encrypt and store new_secret for ref.credential_id
api_key_auth = build_auth_provider(api_key, client=client, policy=policy)
oauth_auth = build_auth_provider(restored, client=client, policy=policy,
                                 ref=CredentialRef(credential_id="cred-42", tenant_id="org-1",
                                                   kind="oauth2_client_credentials"),
                                 on_rotate=persist_rotated)
```

Pass the provider in the runtime: `ConnectorRuntime(tenant=..., auth=oauth_auth, url_policy=policy)`. HTTP
connectors refresh once on HTTP 401. They classify 429 as `RateLimitedError` (honouring Retry-After), 5xx as
transient and other 4xx as permanent.

## 7. Canonical record creation

```python
from integration_core import CanonicalRecord, ExternalId, Provenance, content_hash

supplier = CanonicalRecord(
    tenant_id="org-1", entity_type="supplier", schema_version=1,
    external_id=ExternalId(system="sap_erp", id="0000100042", namespace="LFA1"),
    provenance=Provenance(connector_type="rest_api_source", connector_id="conn-7",
                          source_ref="GET /v2/suppliers?cursor=abc"),
    payload={"supplier_id": "0000100042", "name": "Acme Supplies GmbH", "country": "DE", "vat_id": "DE123456789"},
)
print(supplier.external_id.id, content_hash(supplier.payload)[:12])
```

`RecordProcessor` builds this envelope for you from the mapped and validated payload. Build it directly when your own
code produces records, for example from AI document extraction, before handing them to target sync.

## 8. Field mapping and transformations

```python
from integration_core import MappingSpec, FieldMapping, TransformStep, MappingEngine

supplier_mapping = MappingSpec(
    source_entity="suppliers", target_entity="suppliers", key_field="supplier_id", id_source="LIFNR",
    updated_at_source="AEDAT",
    fields=[
        FieldMapping(target="supplier_id", source="LIFNR", type="string", required=True,
                     transforms=[TransformStep(op="trim")]),
        FieldMapping(target="name", sources=["NAME1", "NAME2"], type="string", required=True,
                     transforms=[TransformStep(op="concat", args={"separator": " "}),
                                 TransformStep(op="collapse_whitespace")]),
        FieldMapping(target="country", source="LAND1", type="string",
                     transforms=[TransformStep(op="uppercase")]),
        FieldMapping(target="payment_terms_days", source="ZTERM", type="integer",
                     transforms=[TransformStep(op="map_values", args={"mapping": {"Z030": 30, "Z060": 60},
                                                                      "fallback": "null"})]),
        FieldMapping(target="blocked", source="SPERR", type="boolean", default=False,   # SAP flag: "X" = blocked
                     transforms=[TransformStep(op="map_values", args={"mapping": {"X": True}, "fallback": "null"})]),
    ])
engine = MappingEngine()
assert not [i for i in engine.validate_spec(supplier_mapping) if i.severity == "error"]
res = engine.apply(supplier_mapping, {"LIFNR": " 100042 ", "NAME1": "Acme", "NAME2": " Supplies  GmbH",
                                      "LAND1": "de", "ZTERM": "Z030", "SPERR": "X"})
assert res.output["blocked"] is True and not res.issues
print(res.output)
print(supplier_mapping.fingerprint()[:12])   # store with each immutable mapping version
```

Mappings are data, not code, so store them as JSON (`spec.model_dump(mode="json")`). Version them immutably.
To add domain-neutral transforms, copy the registry and register your own op on the copy. Never use `eval`.

## 9. Validation

```python
from pydantic import BaseModel, Field
from integration_core import EntitySchema, FieldSpec, Rule, RuleValidator
from integration_core.validation import PydanticModelValidator, CompositeValidator

supplier_schema = EntitySchema(entity_type="supplier", version=1, key_field="supplier_id", fields=[
    FieldSpec(name="supplier_id", required=True, rules=[Rule(kind="not_blank")]),
    FieldSpec(name="name", required=True, rules=[Rule(kind="min_length", value=2)]),
    FieldSpec(name="country", rules=[Rule(kind="country_code")]),
])

class SupplierModel(BaseModel):          # optional stricter typed model
    supplier_id: str
    name: str
    payment_terms_days: int | None = Field(default=None, ge=0, le=180)

validator = CompositeValidator([RuleValidator(supplier_schema.fields), PydanticModelValidator(SupplierModel)])
result = validator.validate({"supplier_id": "100042", "name": "A", "country": "Narnia", "payment_terms_days": 400})
for issue in result.issues:
    print(issue.path, issue.code, issue.message, issue.validator)   # field-level, with provenance
```

Pass `entity_schema=supplier_schema` in `PipelineConfig` so every record is validated before any write. Invalid
records come back as `quarantined` outcomes carrying their issues.

## 10. Synchronization job creation

**Option A, embedded:** Project 2 runs the pipeline itself. A job is a loop over source pages. Persist each
batch's outcomes, record states and cursor in one transaction. This example reads the Project 1 sample legacy
database and writes to an in-memory target:

```python
import asyncio
from integration_core import (ConnectorRuntime, TenantContext, PipelineConfig, RecordProcessor, RecordState,
                              RetryPolicy, ConflictPolicy, TargetConnector, ConnectorSpec, ConnectorKind,
                              Capability, TargetRecord, WriteResult, MappingSpec, FieldMapping, TransformStep)
import integration_core.connectors.builtin
from integration_core.connectors import default_connector_registry as registry
from integration_core.sync import InMemoryIdempotencyStore
from pydantic import BaseModel

class NoConfig(BaseModel):
    pass

class DictTarget(TargetConnector):
    spec = ConnectorSpec(type="dict_target", display_name="Dict target", kind=ConnectorKind.TARGET,
                         config_model=NoConfig, capabilities=frozenset({Capability.WRITE, Capability.LOOKUP}))
    rows: dict = {}
    async def get(self, entity, key):
        return TargetRecord(key=key, data=self.rows[key]) if key in self.rows else None
    async def upsert(self, entity, key, payload, *, idempotency_key=None):
        op = "updated" if key in self.rows else "created"
        self.rows[key] = payload
        return WriteResult(key=key, operation=op)

class States:                                   # RecordStateStore: use a DB table in production
    def __init__(self): self.data = {}
    async def get(self, external_id): return self.data.get(external_id)

async def run_job():
    tenant = TenantContext(tenant_id="org-1", actor_id="job-runner")
    source = registry.create("legacy_sql", {"database": "legacy_erp.sqlite", "tables": [
        {"entity": "customers", "table": "CUST_MASTER", "id_column": "CUST_NO", "updated_at_column": "LAST_UPD_TS"}]},
        ConnectorRuntime(tenant=tenant, sqlite_root="sample_data"))
    target, states = DictTarget({}, ConnectorRuntime(tenant=tenant)), States()
    spec = MappingSpec(source_entity="customers", target_entity="customers", key_field="id", id_source="CUST_NO",
                       fields=[FieldMapping(target="id", source="CUST_NO", required=True),
                               FieldMapping(target="name", source="CUST_NM",
                                            transforms=[TransformStep(op="collapse_whitespace")])])
    proc = RecordProcessor(PipelineConfig(tenant_id="org-1", source_connector_id="erp", source_system="legacy_erp",
                                          target_connector_id="dict", target_entity="customers", mapping=spec,
                                          conflict_policy=ConflictPolicy.SOURCE_WINS, retry=RetryPolicy(max_attempts=4)),
                           target=target, idempotency=InMemoryIdempotencyStore(), state=states)
    counts, cursor = {}, None
    async with source, target:
        async for page in source.fetch("customers", cursor, batch_size=25):
            for raw in page.records:
                out = await proc.process(raw)
                counts[out.status] = counts.get(out.status, 0) + 1
                if out.succeeded and out.written_payload is not None:
                    states.data[out.external_id] = RecordState(target_key=out.target_key, content_hash=out.content_hash,
                                                               baseline=out.written_payload,
                                                               source_updated_at=raw.updated_at)
            cursor = page.cursor          # commit outcomes + states + cursor together, then continue
    return counts

print(asyncio.run(run_job()))
```

**Option B, through the Project 1 service:** if Project 2 delegates generic data synchronization to a running
Project 1 deployment, create jobs over its REST API. Use a service account in the target organization.

```bash
curl -X POST "$P1/api/v1/jobs" -H "Authorization: Bearer $TOKEN" -H "X-Org-Id: $ORG" \
     -H "Content-Type: application/json" \
     -d '{"mapping_id": "<uuid>", "mode": "incremental", "batch_size": 50, "max_attempts": 4}'
curl "$P1/api/v1/jobs/<job_id>" -H "Authorization: Bearer $TOKEN" -H "X-Org-Id: $ORG"   # status + stats
```

Job states: `queued`, `running`, `retry_waiting`, `partially_completed`, `completed`, `failed`, `cancelled`.

## 11. Idempotency and retry usage

```python
import asyncio
from integration_core import make_idempotency_key, retry_async, RetryPolicy, TransientError, content_hash
from integration_core.sync import InMemoryIdempotencyStore, TokenBucket

payload = {"supplier_id": "100042", "name": "Acme"}
key = make_idempotency_key(tenant_id="org-1", connector_id="finance-api", entity="suppliers",
                           external_id="100042", discriminator=content_hash(payload))   # or the inbound event id

async def demo():
    store = InMemoryIdempotencyStore()     # production: a unique-constraint table; claim = INSERT … ON CONFLICT DO NOTHING
    assert await store.claim(key) is True
    assert await store.claim(key) is False             # second delivery of the same intent → skip

    calls = {"n": 0}
    async def flaky_write():
        calls["n"] += 1
        if calls["n"] < 3:
            raise TransientError("503 from finance API")
        return "ok"
    result, attempts = await retry_async(flaky_write, RetryPolicy(max_attempts=5, base_delay=0.01), timeout=10)
    await store.complete(key, {"result": result})
    bucket = TokenBucket(rate_per_sec=20)              # client-side quota guard
    await bucket.acquire()
    return result, attempts

print(asyncio.run(demo()))   # ('ok', 3)
```

The guarantee is **at-least-once delivery with idempotent processing**. Send the key to targets that support it
(`Idempotency-Key`). For financial targets, also deduplicate on a business key in your own database.

## 12. DLQ inspection and replay

`RecordProcessor` returns `dead_lettered` outcomes, and the application persists them. The core decides
replay eligibility:

```python
from integration_core import ReplayPolicy, ErrorCategory, PermanentError
from integration_core.sync import DeadLetter

policy = ReplayPolicy(max_replays=5)
err = PermanentError("Target rejected: invalid tax code").to_sync_error()
letter = DeadLetter(tenant_id="org-1", job_id="job-9", record_ref="result-123", external_id="100042",
                    error=err, attempts=1, replay_eligible=policy.is_eligible(err.category)[0])
print(letter.error.category, letter.replay_eligible)                 # target_rejected False
print(policy.is_eligible(ErrorCategory.RATE_LIMITED, replay_count=1))  # (True, 'eligible')
```

To replay, run the stored source record through `RecordProcessor.process(raw)` again with the **original**
mapping version. Idempotency keys and record states make that safe. Data errors are never replayed: fix the
data or mapping and *reprocess* instead.

When using a Project 1 deployment, these endpoints are tenant-scoped and audited:

```text
GET  /api/v1/dead-letters?status=open&eligible=true&job_id=…
POST /api/v1/dead-letters/replay     {"ids": ["…"]}            → {"jobs": ["<replay job id>"]}
POST /api/v1/dead-letters/discard    {"ids": ["…"], "reason": "…"}
GET  /api/v1/quarantine?status=open  ·  POST /api/v1/quarantine/reprocess {"ids": [...]}
```

## 13. Audit and reconciliation integration

```python
import asyncio
from integration_core import ReconciliationLedger, content_hash
from integration_core.observability import AuditEvent, InMemoryAuditSink

sink = InMemoryAuditSink()          # production: implement AuditSink.emit → append-only table
asyncio.run(sink.emit(AuditEvent(tenant_id="org-1", actor_id="user-7", action="supplier_sync.replayed",
                                 resource_type="dead_letter", resource_id="dl-1",
                                 details={"count": 3, "api_token": "secret"})))
print(sink.events[0].details)       # sensitive keys are redacted before reaching any sink

ledger = ReconciliationLedger(scope="job-9", source_total=3)
for ext, disposition in [("S-1", "created"), ("S-2", "unchanged"), ("S-3", "quarantined")]:
    ledger.record(ext, disposition)
expected = {"supplier_id": "S-1", "name": "Acme"}
ledger.verify_target("S-1", content_hash(expected), expected, content_hash(expected))
report = ledger.finish()
print(report.balanced, report.summary()["dispositions"])
csv_text = report.to_csv()          # spreadsheet-formula-injection safe
```

## 14. Configuration and dependency requirements

- **Python 3.12+.** Runtime dependencies: `pydantic>=2.8`, `httpx>=0.27`, `cryptography>=42`. Optional extra:
  `jsonschema`.
- The core reads **no environment variables**. Project 2 must supply:
  - Encryption keys for `FernetEncryptionProvider`: a list, newest first, rotated by prepending.
  - A production `UrlPolicy()` with **no** private-address exceptions. `UrlPolicy.with_dev_hosts([...])` is only
    for local simulators, with exact `host:port` values.
  - Durable implementations of `IdempotencyStore`, `RecordStateStore`, cursor persistence, the DLQ, an
    `AuditSink` and a `CredentialResolver`. Project 1's SQL versions are in `backend/eip/services/runner.py`,
    `backend/eip/services/credentials.py` and `backend/eip/audit.py`; use them as references.
  - An `Authorizer` (for example `RoleMatrixAuthorizer`), with `require()` called before every tenant-owned
    operation.
  - A `MetricsHook` (Prometheus or OpenTelemetry bridge) and `configure_json_logging()` at startup.
  - `sqlite_root` and an `ObjectStore` only if you use the SQLite or CSV connectors.
- Bind `tenant_scope(TenantContext(...))` and a correlation ID for every request or job, so logs, audit events and
  lifecycle events carry them.

## 15. Shared infrastructure vs Project 2 domain logic

| Belongs in `integration-core` (shared, domain-neutral) | Belongs in Project 2 (domain, never in the core) |
|---|---|
| Connector SDK, finance-system connectors as **generic** REST/SQL/file adapters | Invoice document extraction (OCR / AI) |
| Credential models, encryption, OAuth2 refresh, redaction | Invoice arithmetic, tax calculations |
| Canonical envelope, entity schemas *as data* (e.g. a `supplier` schema defined in Project 2 config) | Supplier verification business rules |
| Mapping engine + generic transforms | Purchase-order and goods-receipt matching |
| Validation framework (rules, Pydantic, JSON Schema) | Duplicate-invoice decision rules |
| Retry, rate limiting, idempotency, cursors, DLQ, replay eligibility | Approval policies, separation of duties |
| Conflict detection/resolution primitives | Workflow states and transitions |
| Reconciliation ledger | Payment instruction authorization |
| Audit/lifecycle/metrics interfaces, tenant context, authz hook | AP dashboards, AP-specific UI |
| Webhook verification and event parsing | Any payment execution, always behind Project 2's own approval controls |

Rules:
1. Project 2 never edits core files inside its own repository. Changes to the core go to Project 1 as a versioned
   release, as described in `COMPATIBILITY_POLICY.md`.
2. **No payment execution capability is ever added to the core.** A connector that writes to a payment system
   must live in Project 2. It must only be callable after Project 2's approval and separation-of-duties checks,
   and it must be audited.
3. Entity definitions for suppliers, purchase orders and invoices are **Project 2 configuration**: `EntitySchema`
   instances or JSON. They are not core code.

See `PROJECT2_INTEGRATION_MAP.md` for the requirement-by-requirement mapping.
