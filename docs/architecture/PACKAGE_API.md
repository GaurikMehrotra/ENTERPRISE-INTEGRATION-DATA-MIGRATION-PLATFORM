# integration-core: Public Package API

Package `integration-core` **0.1.1**, public API version **`1`** (`integration_core.API_VERSION`).

## What counts as public

1. Every name listed in the `__all__` of the modules below. These tables are generated from `__all__`, so they
   are complete.
2. Documented fields, methods and signatures of those names.
3. The entry-point group `integration_core.connectors`, used for third-party connector registration.
4. The data contracts that callers persist or exchange:
   - the `MappingSpec` JSON shape;
   - the `CanonicalRecord` envelope;
   - the `ErrorCategory` values;
   - the idempotency-key derivation in `make_idempotency_key`;
   - the webhook signature format `t=<unix>,v1=<hex>`;
   - the ciphertext format of `FernetEncryptionProvider`.

**Internal (may change at any time):**
- names that start with `_`;
- modules that are not listed here, such as `integration_core.connectors.http`, `integration_core.security.redaction` internals and `integration_core.sync.primitives` internals;
- the concrete transform implementations, but not their registered names or arguments.

Prefer the shortest import path that works: top-level names first (`from integration_core import RecordProcessor`), then subpackages
(`from integration_core.security import UrlPolicy`). Breaking changes follow `COMPATIBILITY_POLICY.md`.

## Key signatures

```python
# Connectors
class SourceConnector(Connector):
    spec: ClassVar[ConnectorSpec]
    def __init__(self, config: BaseModel | dict, runtime: ConnectorRuntime): ...
    async def list_entities(self) -> list[EntityDescriptor]: ...
    def fetch(self, entity: str, cursor: Cursor | None, batch_size: int) -> AsyncIterator[SourcePage]: ...
    async def sample(self, entity: str, limit: int = 20) -> list[RawRecord]: ...

class TargetConnector(Connector):
    async def get(self, entity: str, key: str) -> TargetRecord | None: ...
    async def upsert(self, entity: str, key: str, payload: dict, *, idempotency_key: str | None = None) -> WriteResult: ...
    async def list_records(self, entity: str, limit: int = 1000) -> list[TargetRecord]: ...   # optional (Capability.LIST)

# Pipeline
RecordProcessor(cfg: PipelineConfig, *, target: TargetConnector, idempotency: IdempotencyStore,
                state: RecordStateStore, engine: MappingEngine | None = None,
                metrics: MetricsHook | None = None, on_retry: RetryCallback | None = None)
await processor.process(raw: RawRecord, *, force_write: bool = False) -> RecordOutcome

# Reliability
await retry_async(fn, policy: RetryPolicy, *, timeout=None, on_retry=None) -> tuple[T, int]   # (result, attempts)
make_idempotency_key(*, tenant_id, connector_id, entity, external_id, discriminator) -> str
ReplayPolicy().is_eligible(category: ErrorCategory, replay_count: int = 0) -> tuple[bool, str]
class IdempotencyStore(Protocol):            # claim MUST be atomic (e.g. INSERT … ON CONFLICT DO NOTHING)
    async def claim(self, key: str) -> bool: ...
    async def complete(self, key: str, result: dict) -> None: ...
    async def release(self, key: str) -> None: ...
class CursorStore(Protocol):
    async def load(self, scope: str) -> Cursor | None: ...
    async def save(self, scope: str, cursor: Cursor) -> None: ...

# Mapping & validation
MappingEngine().apply(spec: MappingSpec, record: dict) -> MappingResult
MappingEngine().validate_spec(spec, *, source_fields=None, target_fields=None) -> list[MappingIssue]
RuleValidator(fields: list[FieldSpec]).validate(payload: dict) -> ValidationResult

# Security
FernetEncryptionProvider(keys: list[str])              # keys[0] encrypts; all keys decrypt (rotation)
provider.encrypt(plaintext: bytes, *, associated_data: bytes = b"") -> bytes
build_auth_provider(secret, *, client, policy, ref=None, on_rotate=None) -> AuthProvider
validate_url(url: str, policy: UrlPolicy) -> tuple[str, int]   # (host, port); raises SecurityViolation
build_guarded_client(policy: UrlPolicy, *, timeout: float = 15.0, **kwargs) -> httpx.AsyncClient  # connect-time IP checks
redact(value, *, extra_keys=None) -> Any

# Context, authorization, webhooks
with tenant_scope(TenantContext(tenant_id=..., actor_id=...)): ...
require(authorizer, principal, action: str, resource: ResourceRef) -> None      # raises AccessDenied; cross-tenant always denied
verify_signature(secret: str, body: bytes, header: str | None, *, tolerance_seconds: int = 300, now: float | None = None) -> int  # returns the signed timestamp; raises SecurityViolation
```

## Outcome statuses and error categories

| `RecordOutcome.status` | Meaning | Typical destination |
|---|---|---|
| `created` / `updated` | Written to the target | success |
| `unchanged` | Content hash equals the last written baseline, or the target already holds the value | success (no write) |
| `duplicate` | Idempotency key already claimed, or the target reported an idempotent replay | success (no second write) |
| `stale` | Source `updated_at` is older than the last synced version | skipped |
| `quarantined` | Malformed, mapping or validation failure | quarantine (fix and reprocess) |
| `dead_lettered` | Write failed permanently or after the retry budget | DLQ (replay if eligible) |
| `conflict` | Both sides changed the same fields and policy is `manual` | conflict queue |

`ErrorCategory` values:
- **Transient** (retried by `retry_async`; default replay-eligible): `transient`, `rate_limited`, `timeout`.
- **Data** (quarantined; never retried): `validation`, `mapping`, `malformed`.
- **Other:**
  - `authentication` and `configuration`: dead-lettered; replay-eligible once fixed.
  - `target_rejected`: permanent target 4xx; not replay-eligible.
  - `authorization`, `conflict`, `duplicate`, `security`, `internal`.

The default `ReplayPolicy` allows replay for `transient`, `rate_limited`, `timeout`, `authentication` and
`configuration`, at most 5 times.

## Registered transform operations

Arguments are validated. There is no expression evaluation.

`trim`, `collapse_whitespace`, `lowercase`, `uppercase`, `title_case`, `replace`, `digits_only`, `truncate`, `split`,
`format`, `map_values`, `to_string`, `to_integer`, `to_decimal`, `to_float`, `to_boolean`, `to_date`, `to_datetime`,
`default`, `null_if_empty`, `concat`, `coalesce`.

To list them with their argument schemas: `default_registry.list()` / `op.describe()`.

## Module reference

### `integration_core`

| Name | Kind | Summary |
|---|---|---|
| `API_VERSION` | constant | `'1'` |
| `AccessDenied` | exception | Raised by `require()` / authorizers when a principal may not perform an action (incl. any cross-tenant access). |
| `AuthenticationError` | exception | Credentials rejected or expired after a refresh attempt (category `authentication`; replay-eligible once fixed). |
| `Authorizer` | class | Protocol: `allowed(principal, action, resource) -> bool`. Plug in your own policy engine. |
| `CanonicalRecord` | class | The unit of data moving through every pipeline stage. |
| `Capability` | enum | Values: `read`, `write`, `incremental`, `pagination`, `upsert`, `lookup`, `list`, `idempotency_keys`, `schema_discovery`, `webhooks`, `file_upload` |
| `ConfigurationError` | exception | Connector or mapping misconfiguration (category `configuration`). |
| `ConflictPolicy` | enum | Values: `source_wins`, `target_wins`, `newest_wins`, `manual` |
| `Connector` | class | Abstract base for all connectors: config + `ConnectorRuntime`, `open/close`, async context manager, `health_check()`, lifecycle `emit()`. |
| `ConnectorKind` | enum | Values: `source`, `target` |
| `ConnectorRegistry` | class | Type registry: `register(cls)`, `get(type)`, `specs(kind)`, `validate_config(type, cfg)`, `create(type, cfg, runtime)`, `load_entry_points()`. |
| `ConnectorRuntime` | class | Dataclass with everything environment-specific: `tenant`, `connector_id`, `auth`, `url_policy`, `object_store`, `sqlite_root`, `metrics`, `listeners`, `http_client_factory`. |
| `ConnectorSpec` | class | Frozen dataclass: `type`, `display_name`, `kind`, `config_model`, `capabilities`, `auth_types`, `description`, `is_demo`; `describe()` for catalogs. |
| `Cursor` | class | Opaque resume point. `kind` tells connectors how to interpret `value`. |
| `EntitySchema` | class | Declarative description of a canonical entity version. |
| `EntitySchemaRegistry` | class | Registry of entity schemas keyed by (entity_type, version). |
| `ErrorCategory` | enum | Values: `validation`, `mapping`, `malformed`, `duplicate`, `conflict`, `transient`, `rate_limited`, `timeout`, `authentication`, `authorization`, `target_rejected`, `configuration`, `security`, `internal` |
| `ExternalId` | class | Identity of a record inside one external system. |
| `FieldMapping` | class | Maps one target field from one or more source paths. |
| `FieldSpec` | class | Canonical field: `name` (dotted path), `type`, `required`, `description`, `rules: list[Rule]`. |
| `HealthReport` | class | `status`, `message`, `latency_ms`, `checked_at`, `details` — safe to show operators. |
| `HealthStatus` | enum | Values: `healthy`, `degraded`, `unhealthy`, `unknown` |
| `IdempotencyStore` | class | Durable store. `claim` must be atomic (e.g. INSERT ... ON CONFLICT DO NOTHING). |
| `IntegrationError` | exception | Base error. `safe_message` must never contain secrets or raw payloads. |
| `MalformedRecordError` | exception | Source record cannot be parsed (category `malformed`; quarantined, never retried). |
| `MappingEngine` | class | `apply(spec, record) -> MappingResult` (output, traces, issues); `validate_spec(spec, source_fields=, target_fields=)`. |
| `MappingSpec` | class | The immutable body of one mapping version. |
| `PermanentError` | exception | Non-retryable failure, e.g. target 4xx rejection (category `target_rejected`; dead-lettered, not replay-eligible by default). |
| `PipelineConfig` | class | Per-run pipeline settings: tenant, connector ids, source system, target entity, `mapping`, `entity_schema`, conflict policies, `retry`, `write_timeout_seconds`. |
| `Principal` | class | Authenticated actor: `id`, `tenant_id`, `roles`, `kind` (user/service). |
| `Provenance` | class | Where a record came from. Kept with the record for audit and replay. |
| `RateLimitedError` | exception | HTTP 429 or equivalent; carries `retry_after` seconds (category `rate_limited`, retried). |
| `RawRecord` | class | A record as read from a source, before mapping. |
| `ReconciliationLedger` | class | Build a report from per-record dispositions plus target verification results. |
| `ReconciliationReport` | class | Result of a `ReconciliationLedger`: source total, dispositions, target checks, `discrepancies`, `balanced`; `summary()`, `to_json()`, `to_csv()` (formula-injection safe). |
| `RecordOutcome` | class | Result of processing one record: `status` (`OutcomeStatus`), issues, traces, error, attempts, idempotency key, target key, write result, new baseline, conflict. |
| `RecordProcessor` | class | The shared record pipeline: map → validate → canonical envelope → stale/unchanged check → idempotency claim → lookup → conflict resolution → upsert with retry. `process(raw, force_write=False)`. |
| `RecordState` | class | What we know about a record from previous successful syncs. |
| `RecordStateStore` | class | Protocol: `async get(external_id) -> RecordState | None` — last successfully written baseline per record (app-owned persistence). |
| `ReplayPolicy` | class | Decides whether a failed record may be replayed by an operator. |
| `ResourceRef` | class | Resource being accessed: `type`, `id`, `tenant_id`. |
| `RetryPolicy` | class | `max_attempts`, `base_delay`, `max_delay`, `multiplier`, `jitter` (full/equal/none), `respect_retry_after`, `max_retry_after`. |
| `RoleMatrixAuthorizer` | class | Simple role -> allowed actions matrix (supports '*' and 'prefix.*' wildcards). |
| `Rule` | class | Validation rule: `kind` (`not_blank`, `email`, `phone`, `country_code`, `currency_code`, `min_length`, `max_length`, `min`, `max`, `one_of`, `pattern`), `value`, optional `message`. |
| `RuleValidator` | class | Validates payloads against `FieldSpec` rules; ReDoS-bounded patterns; returns field-level issues. |
| `SecurityViolation` | exception | Blocked by a security control (SSRF policy, oversized input, path traversal). Message is safe to show. |
| `SourceConnector` | class | Source base: `list_entities()`, `fetch(entity, cursor, batch_size) -> AsyncIterator[SourcePage]`, `sample(entity, limit)`. |
| `SourcePage` | class | One page of source records: `records`, `cursor` (resume point after this page), `has_more`. |
| `SyncError` | class | Serializable error description persisted alongside records, batches and DLQ entries. |
| `TargetConnector` | class | Target base: `get(entity, key)`, `upsert(entity, key, payload, idempotency_key=)`, optional `list_records(entity, limit)`. |
| `TargetRecord` | class | Record as stored in a target: `key`, `data`, `updated_at`, `version`. |
| `TenantContext` | class | Identifies who an operation runs for. Immutable and safe to log. |
| `TransformRegistry` | class | Registry of named, argument-validated transform ops: `register`, `get`, `validate_args`, `apply`, `list`, `copy`. No code evaluation. |
| `TransformStep` | class | One transform in a field pipeline: `op` name + validated `args`. |
| `TransientError` | exception | Retryable failure (network error, 5xx). |
| `ValidationIssue` | class | Field-level problem: `path`, `code`, `message`, `category`, redacted `value_preview`, `validator` (provenance). |
| `ValidationResult` | class | `valid`, `issues`, `validators` (provenance), optional `normalized` payload. |
| `WriteResult` | class | Outcome of a target write: `key`, `operation` (created/updated/unchanged), `target_id`, `status_code`, `replayed`. |
| `__version__` | constant | `'0.1.1'` |
| `classify_exception` | function | Convert any exception into an IntegrationError without leaking internals. |
| `content_hash` | function | SHA-256 of the canonical JSON form of a value (stable across key order). |
| `default_connector_registry` | constant | `<integration_core.connectors.registry.ConnectorRegistry object at 0x7f` |
| `default_registry` | constant | `<integration_core.mapping.transforms.TransformRegistry object at 0x7f8` |
| `get_correlation_id` | function | Current correlation id from contextvars (or None). |
| `make_idempotency_key` | function | Stable key for one *write intent*. |
| `new_correlation_id` | function | Generate a new random correlation id. |
| `register_connector` | function | Class decorator registering into the default registry. |
| `require` | function | Deny by default; always deny cross-tenant access regardless of the authorizer. |
| `retry_async` | function | Run `fn` until success, a permanent error, or `max_attempts`. |
| `set_correlation_id` | function | Bind a correlation id to the current context. |
| `stable_json` | function | Deterministic JSON serialization (sorted keys, compact) used for hashing. |
| `tenant_scope` | function | Bind tenant + correlation id for the duration of a block (async-safe via contextvars). |

### `integration_core.connectors`

| Name | Kind | Summary |
|---|---|---|
| `ENTRY_POINT_GROUP` | constant | `'integration_core.connectors'` |
| `AuthType` | enum | Values: `none`, `api_key`, `oauth2_client_credentials`, `oauth2_refresh_token`, `basic`, `hmac_secret` |
| `Capability` | enum | Values: `read`, `write`, `incremental`, `pagination`, `upsert`, `lookup`, `list`, `idempotency_keys`, `schema_discovery`, `webhooks`, `file_upload` |
| `Connector` | class | Abstract base for all connectors: config + `ConnectorRuntime`, `open/close`, async context manager, `health_check()`, lifecycle `emit()`. |
| `ConnectorKind` | enum | Values: `source`, `target` |
| `ConnectorRegistry` | class | Type registry: `register(cls)`, `get(type)`, `specs(kind)`, `validate_config(type, cfg)`, `create(type, cfg, runtime)`, `load_entry_points()`. |
| `ConnectorRuntime` | class | Dataclass with everything environment-specific: `tenant`, `connector_id`, `auth`, `url_policy`, `object_store`, `sqlite_root`, `metrics`, `listeners`, `http_client_factory`. |
| `ConnectorSpec` | class | Frozen dataclass: `type`, `display_name`, `kind`, `config_model`, `capabilities`, `auth_types`, `description`, `is_demo`; `describe()` for catalogs. |
| `EntityDescriptor` | class | Discovered source entity: `name`, `description`, `supports_incremental`, `fields`. |
| `FieldDescriptor` | class | Discovered field: `path`, `type`, redacted `sample`, `nullable`. |
| `HealthReport` | class | `status`, `message`, `latency_ms`, `checked_at`, `details` — safe to show operators. |
| `HealthStatus` | enum | Values: `healthy`, `degraded`, `unhealthy`, `unknown` |
| `HttpConnectorMixin` | class | Mixed into REST connectors. Requires `self.config.base_url`/`timeout_seconds` /`rate_limit_per_second` and a `runtime`. |
| `NoPagination` | class | Pagination strategy: single request. |
| `OffsetPagination` | class | Pagination strategy: `offset`/`limit` query params. |
| `PageNumberPagination` | class | Pagination strategy: page number + page size params. |
| `PaginationStrategy` | object | Runtime representation of an annotated type. |
| `RawRecord` | class | A record as read from a source, before mapping. |
| `SourceConnector` | class | Source base: `list_entities()`, `fetch(entity, cursor, batch_size) -> AsyncIterator[SourcePage]`, `sample(entity, limit)`. |
| `SourcePage` | class | One page of source records: `records`, `cursor` (resume point after this page), `has_more`. |
| `TargetConnector` | class | Target base: `get(entity, key)`, `upsert(entity, key, payload, idempotency_key=)`, optional `list_records(entity, limit)`. |
| `TargetRecord` | class | Record as stored in a target: `key`, `data`, `updated_at`, `version`. |
| `TokenPagination` | class | Pagination strategy: opaque next-page token read from the response. |
| `WriteResult` | class | Outcome of a target write: `key`, `operation` (created/updated/unchanged), `target_id`, `status_code`, `replayed`. |
| `default_connector_registry` | constant | `<integration_core.connectors.registry.ConnectorRegistry object at 0x7f` |
| `register_connector` | function | Class decorator registering into the default registry. |

### `integration_core.connectors.builtin`

| Name | Kind | Summary |
|---|---|---|
| `CsvSourceConfig` | class | CSV config: `file_key` (object-store key), delimiter, quotechar, encoding, header handling, `id_column`, `updated_at_column`, `max_rows`. |
| `CsvSourceConnector` | class | Streams delimited files from the tenant object store; malformed rows become `parse_error` records (quarantined). |
| `DemoCrmTargetConnector` | class | The simulated CRM bundled with the platform (`demo_systems` service). It persists records, honours idempotency keys and can simulate 429s and 5xx failures. |
| `DemoTargetConfig` | class | Demo CRM target config: `base_url`, `entity`, timeouts, client-side rate limit. DEMO ONLY. |
| `RestEndpoint` | class | REST source endpoint: `entity`, `path`, `records_path`, `id_field`, `updated_at_field`, `incremental_param`. |
| `RestSourceConfig` | class | REST source config: `base_url`, `endpoints`, `pagination`, `page_size`, timeouts, rate limit, static headers, health path. |
| `RestSourceConnector` | class | Generic REST source with pluggable auth, pagination, rate limiting and SSRF-guarded HTTP. |
| `RestTargetConfig` | class | REST target config: `base_url`, `entities`, idempotency header, timeouts, rate limit, static headers. |
| `RestTargetConnector` | class | Generic REST target performing idempotent upserts (PUT/POST) with Idempotency-Key header. |
| `RestTargetEntity` | class | REST target entity: `entity`, `path` template, `upsert_method`, `record_path`, `updated_at_field`, `list_records_path`. |
| `SqlTableSpec` | class | Legacy SQL table exposure: `entity`, `table`, `id_column`, `updated_at_column`, `columns`, `where_equals`. |
| `SqliteSourceConfig` | class | SQLite source config: `database` (file name under the runtime's `sqlite_root`) and `tables`. |
| `SqliteSourceConnector` | class | Read-only (URI `mode=ro`), chunked, keyset/cursor-based reader for legacy SQLite databases. |
| `WebhookSourceConfig` | class | Webhook source config: `entity`, `id_field`, `updated_at_field`, `tolerance_seconds`. |
| `WebhookSourceConnector` | class | Turns verified webhook events into `RawRecord`s for the shared pipeline (`records_from_event`). |
| `sniff_csv` | function | Suggest delimiter/header for an uploaded file (used by upload previews). |

### `integration_core.security`

| Name | Kind | Summary |
|---|---|---|
| `REDACTED` | constant | `'***REDACTED***'` |
| `ApiKeyAuth` | class | Auth provider adding an API key header or query parameter. |
| `ApiKeyCredential` | class | Secret model: `api_key`, `header_name`, `prefix`, `placement`, `query_param`. |
| `AuthProvider` | class | Decorates outgoing requests. `refresh` is called once after a 401. |
| `BasicAuth` | class | Auth provider for HTTP Basic. |
| `BasicCredential` | class | Secret model: `username`, `password`. |
| `CredentialRef` | class | Opaque pointer to a stored credential. Safe to keep in connector config. |
| `CredentialResolver` | class | Protocol: `async resolve(CredentialRef) -> CredentialSecret` — implemented by the app's vault. |
| `CredentialSecret` | object | Runtime representation of an annotated type. |
| `EncryptionProvider` | class | Protocol: `encrypt(plaintext, associated_data=)` / `decrypt(...)`. |
| `FernetEncryptionProvider` | class | AES-128-CBC + HMAC-SHA256 (Fernet) with key rotation via MultiFernet. |
| `GuardedNetworkBackend` | class | Resolves + validates at connect time and connects to the validated IP literal. |
| `HmacSecret` | class | Shared secret for webhook signature verification. |
| `NoAuth` | class | Auth provider that adds nothing. |
| `OAuth2Auth` | class | OAuth2 bearer-token provider for client-credentials and refresh-token grants. |
| `OAuth2ClientCredentials` | class | Secret model: `token_url`, `client_id`, `client_secret`, `scope`, `audience`, `auth_method`. |
| `OAuth2RefreshToken` | class | Authorization-code flow result: a long-lived refresh token (rotated on use if the provider issues a new one). |
| `RedactingFilter` | class | Logging filter that scrubs secrets from messages and structured `extra` fields. |
| `UrlPolicy` | class | Outbound URL policy: allowed schemes/ports, `private_allowlist` of exact `host:port` (dev only), `max_redirects`; `with_dev_hosts()`. |
| `build_auth_provider` | function | Build an `AuthProvider` from a decrypted secret (`on_rotate` callback persists rotated OAuth2 tokens). |
| `build_guarded_client` | function | httpx client whose every TCP connection is SSRF-checked. Never follows redirects itself and ignores proxy environment variables (proxies must be configured expl |
| `credential_fingerprint` | function | Non-reversible hint for operators, e.g. '…a1b2'. |
| `derive_fernet_key` | function | Derive a Fernet key from an arbitrary secret (development convenience only). |
| `dump_credential_secret` | function | Serialize *including* secret values — only for encrypting at rest. |
| `guarded_request` | function | Send a request, validating the URL and each redirect hop against the policy. |
| `is_sensitive_key` | function | True if a field name looks sensitive (password, token, secret, api_key, authorization, …). |
| `parse_credential` | function | Parse a dict into the discriminated `CredentialSecret` union (by `kind`). |
| `redact` | function | Return a deep copy of `value` with sensitive keys masked and inline secrets scrubbed. |
| `redact_text` | function | Scrub inline secrets (bearer tokens, key=value secrets) from free text. |
| `resolve_and_check` | function | Resolve a hostname and verify every address against the `UrlPolicy`. |
| `validate_url` | function | Static checks (scheme, userinfo, host, port, and literal IP / `localhost` addresses against the private-address rules). Returns (host, port). |

### `integration_core.mapping`

| Name | Kind | Summary |
|---|---|---|
| `FieldMapping` | class | Maps one target field from one or more source paths. |
| `FieldTrace` | class | Per-field preview trace: target, source, original value, value after each step, final value, error, `used_default`. |
| `MappingEngine` | class | `apply(spec, record) -> MappingResult` (output, traces, issues); `validate_spec(spec, source_fields=, target_fields=)`. |
| `MappingIssue` | class | Spec-level problem found by `validate_spec`: `severity` (error/warning), `path`, `message`. |
| `MappingResult` | class | `output`, `traces`, `issues` from `MappingEngine.apply`. |
| `MappingSpec` | class | The immutable body of one mapping version. |
| `NoArgs` | class | Args model for transforms without arguments. |
| `TransformError` | exception | Raised by an operation when the input cannot be converted. Message is operator-facing. |
| `TransformOp` | class | A registered transform: `name`, `description`, `category`, `args_model`, pure function. |
| `TransformRegistry` | class | Registry of named, argument-validated transform ops: `register`, `get`, `validate_args`, `apply`, `list`, `copy`. No code evaluation. |
| `TransformStep` | class | One transform in a field pipeline: `op` name + validated `args`. |
| `default_registry` | constant | `<integration_core.mapping.transforms.TransformRegistry object at 0x7f8` |

### `integration_core.validation`

| Name | Kind | Summary |
|---|---|---|
| `CompositeValidator` | class | Runs validators in order and merges results (all validators run; no short-circuit). |
| `FieldSpec` | class | Canonical field: `name` (dotted path), `type`, `required`, `description`, `rules: list[Rule]`. |
| `FieldType` | object | Literal of canonical field types: string, integer, number, decimal, boolean, date, datetime, object, array, any. |
| `JsonSchemaValidator` | class | Validate against a JSON Schema document. Requires the `jsonschema` extra. |
| `PydanticModelValidator` | class | Validate (and coerce) a payload with a Pydantic v2 model. |
| `Rule` | class | Validation rule: `kind` (`not_blank`, `email`, `phone`, `country_code`, `currency_code`, `min_length`, `max_length`, `min`, `max`, `one_of`, `pattern`), `value`, optional `message`. |
| `RuleValidator` | class | Validates payloads against `FieldSpec` rules; ReDoS-bounded patterns; returns field-level issues. |
| `ValidationIssue` | class | Field-level problem: `path`, `code`, `message`, `category`, redacted `value_preview`, `validator` (provenance). |
| `ValidationResult` | class | `valid`, `issues`, `validators` (provenance), optional `normalized` payload. |
| `Validator` | class | Protocol: `name` + `validate(payload) -> ValidationResult`. |
| `field_specs_to_json_schema` | function | Export field specs as JSON Schema (flat dotted names become nested objects). |

### `integration_core.sync`

| Name | Kind | Summary |
|---|---|---|
| `AttemptRecord` | class | Retry callback payload: attempt number, classified error, scheduled delay. |
| `BatchDeduplicator` | class | Detect duplicates of the same external id inside one run (keep the newest). |
| `BatchStats` | class | Counters for a batch/job (created, updated, unchanged, quarantined, dead_lettered, retries, …). |
| `ConflictDecision` | class | Resolution result: `action` (write/skip/manual), merged `payload`, `conflicts`, `policy_applied`, `reason`. |
| `ConflictPolicy` | enum | Values: `source_wins`, `target_wins`, `newest_wins`, `manual` |
| `Cursor` | class | Opaque resume point. `kind` tells connectors how to interpret `value`. |
| `CursorStore` | class | Persist cursors *in the same transaction* as the batch results they cover. |
| `DeadLetter` | class | DLQ entry: tenant, job, record ref, external id, classified `SyncError`, attempts, `replay_eligible`. |
| `DeadLetterSink` | class | Protocol: `async put(DeadLetter)`. |
| `Discrepancy` | class | Reconciliation finding: `external_id`, `kind` (missing_in_target, content_mismatch, unaccounted, unexpected_in_target), detail, hashes. |
| `FieldConflict` | class | One conflicting field: `field`, `baseline_value`, `source_value`, `target_value`. |
| `IdempotencyStore` | class | Durable store. `claim` must be atomic (e.g. INSERT ... ON CONFLICT DO NOTHING). |
| `InMemoryIdempotencyStore` | class | Process-local `IdempotencyStore` for tests and examples (not durable). |
| `OutcomeStatus` | object | Literal: created, updated, unchanged, duplicate, stale, quarantined, dead_lettered, conflict. |
| `PipelineConfig` | class | Per-run pipeline settings: tenant, connector ids, source system, target entity, `mapping`, `entity_schema`, conflict policies, `retry`, `write_timeout_seconds`. |
| `ReconciliationLedger` | class | Build a report from per-record dispositions plus target verification results. |
| `ReconciliationReport` | class | Result of a `ReconciliationLedger`: source total, dispositions, target checks, `discrepancies`, `balanced`; `summary()`, `to_json()`, `to_csv()` (formula-injection safe). |
| `RecordOutcome` | class | Result of processing one record: `status` (`OutcomeStatus`), issues, traces, error, attempts, idempotency key, target key, write result, new baseline, conflict. |
| `RecordProcessor` | class | The shared record pipeline: map → validate → canonical envelope → stale/unchanged check → idempotency claim → lookup → conflict resolution → upsert with retry. `process(raw, force_write=False)`. |
| `RecordState` | class | What we know about a record from previous successful syncs. |
| `RecordStateStore` | class | Protocol: `async get(external_id) -> RecordState | None` — last successfully written baseline per record (app-owned persistence). |
| `ReplayPolicy` | class | Decides whether a failed record may be replayed by an operator. |
| `RetryPolicy` | class | `max_attempts`, `base_delay`, `max_delay`, `multiplier`, `jitter` (full/equal/none), `respect_retry_after`, `max_retry_after`. |
| `TimeoutPolicy` | class | `connect`, `read`, `total` seconds. |
| `TokenBucket` | class | Client-side limiter to stay under a known external quota (per connector instance). |
| `achunked` | function | Async version of `chunked` for async iterables. |
| `chunked` | function | Split an iterable into lists of at most `size` items (`size` must be >= 1, else `ValueError`). |
| `classify_outcome_destination` | function | Map an `ErrorCategory` to its destination: `quarantine`, `dead_letter`, `conflict` or `skip`. |
| `detect_conflicts` | function | Three-way comparison (baseline, source, target) returning `FieldConflict`s. |
| `make_idempotency_key` | function | Stable key for one *write intent*. |
| `parse_retry_after` | function | Parse a Retry-After header (seconds or HTTP date) into seconds. |
| `resolve_conflicts` | function | Apply record-level policy with optional per-field overrides. |
| `retry_async` | function | Run `fn` until success, a permanent error, or `max_attempts`. |

### `integration_core.observability`

| Name | Kind | Summary |
|---|---|---|
| `AuditEvent` | class | Append-only audit fact. `details` is redacted before it reaches any sink. |
| `AuditSink` | class | Protocol: `async emit(AuditEvent)`; the app owns the durable audit log behind it. |
| `EventListener` | class | Callable receiving `LifecycleEvent`s (connector opened, rate limited, retry, auth refreshed, error). |
| `InMemoryAuditSink` | class | Audit sink collecting events in memory (tests). |
| `InMemoryMetrics` | class | Metrics hook collecting counters/observations in memory (tests). |
| `JsonFormatter` | class | One JSON object per line with correlation id and tenant automatically attached. |
| `LifecycleEvent` | class | Connector lifecycle event: `type`, `connector_type`, `connector_id`, `tenant_id`, redacted `detail`, `occurred_at`. |
| `LifecycleEventType` | enum | Values: `connector.opened`, `connector.closed`, `connector.health_checked`, `connector.rate_limited`, `connector.retry`, `connector.auth_refreshed`, `connector.error` |
| `MetricsHook` | class | Protocol: `increment(name, value=1, **labels)` and `observe(name, value, **labels)` — bridge to Prometheus etc. |
| `NoopMetrics` | class | Metrics hook that discards everything. |
| `configure_json_logging` | function | Install the JSON formatter + redacting filter on the root logger. |
| `get_logger` | function | Namespaced logger helper. |
| `log_event` | function | Structured log helper adding tenant and correlation id. |

### `integration_core.canonical`

| Name | Kind | Summary |
|---|---|---|
| `ExternalId` | class | Identity of a record inside one external system. |
| `Provenance` | class | Where a record came from. Kept with the record for audit and replay. |
| `stable_json` | function | Deterministic JSON serialization (sorted keys, compact) used for hashing. |
| `content_hash` | function | SHA-256 of the canonical JSON form of a value (stable across key order). |
| `CanonicalRecord` | class | The unit of data moving through every pipeline stage. |
| `EntitySchema` | class | Declarative description of a canonical entity version. |
| `EntitySchemaRegistry` | class | Registry of entity schemas keyed by (entity_type, version). |

### `integration_core.context`

| Name | Kind | Summary |
|---|---|---|
| `TenantContext` | class | Identifies who an operation runs for. Immutable and safe to log. |
| `new_correlation_id` | function | Generate a new random correlation id. |
| `get_correlation_id` | function | Current correlation id from contextvars (or None). |
| `set_correlation_id` | function | Bind a correlation id to the current context. |
| `get_tenant_context` | function | Current `TenantContext` bound by `tenant_scope()` (or None). |
| `tenant_scope` | function | Bind tenant + correlation id for the duration of a block (async-safe via contextvars). |

### `integration_core.errors`

| Name | Kind | Summary |
|---|---|---|
| `ErrorCategory` | enum | Values: `validation`, `mapping`, `malformed`, `duplicate`, `conflict`, `transient`, `rate_limited`, `timeout`, `authentication`, `authorization`, `target_rejected`, `configuration`, `security`, `internal` |
| `TRANSIENT_CATEGORIES` | constant | `frozenset({<ErrorCategory.TIMEOUT: 'timeout'>, <ErrorCategory.RATE_LIM` |
| `QUARANTINE_CATEGORIES` | constant | `frozenset({<ErrorCategory.VALIDATION: 'validation'>, <ErrorCategory.MA` |
| `IntegrationError` | exception | Base error. `safe_message` must never contain secrets or raw payloads. |
| `TransientError` | exception | Retryable failure (network error, 5xx). |
| `RateLimitedError` | exception | HTTP 429 or equivalent; carries `retry_after` seconds (category `rate_limited`, retried). |
| `TimeoutError_` | exception | Operation exceeded its timeout (category `timeout`, retried). |
| `PermanentError` | exception | Non-retryable failure, e.g. target 4xx rejection (category `target_rejected`; dead-lettered, not replay-eligible by default). |
| `AuthenticationError` | exception | Credentials rejected or expired after a refresh attempt (category `authentication`; replay-eligible once fixed). |
| `ConfigurationError` | exception | Connector or mapping misconfiguration (category `configuration`). |
| `SecurityViolation` | exception | Blocked by a security control (SSRF policy, oversized input, path traversal). Message is safe to show. |
| `MalformedRecordError` | exception | Source record cannot be parsed (category `malformed`; quarantined, never retried). |
| `SyncError` | class | Serializable error description persisted alongside records, batches and DLQ entries. |
| `classify_exception` | function | Convert any exception into an IntegrationError without leaking internals. |

### `integration_core.authz`

| Name | Kind | Summary |
|---|---|---|
| `Principal` | class | Authenticated actor: `id`, `tenant_id`, `roles`, `kind` (user/service). |
| `ResourceRef` | class | Resource being accessed: `type`, `id`, `tenant_id`. |
| `AccessDenied` | exception | Raised by `require()` / authorizers when a principal may not perform an action (incl. any cross-tenant access). |
| `Authorizer` | class | Protocol: `allowed(principal, action, resource) -> bool`. Plug in your own policy engine. |
| `require` | function | Deny by default; always deny cross-tenant access regardless of the authorizer. |
| `RoleMatrixAuthorizer` | class | Simple role -> allowed actions matrix (supports '*' and 'prefix.*' wildcards). |

### `integration_core.webhooks`

| Name | Kind | Summary |
|---|---|---|
| `DEFAULT_TOLERANCE_SECONDS` | constant | `300` |
| `MAX_BODY_BYTES` | constant | `1048576` |
| `sign_payload` | function | Produce an `X-EIP-Signature` value `t=<unix>,v1=<hmac-sha256 hex>` for a body. |
| `verify_signature` | function | Verify and return the signed timestamp. Raises SecurityViolation on any failure. |
| `WebhookEvent` | class | Generic event envelope accepted by the platform's webhook endpoints. |
| `parse_event` | function | Parse and validate a webhook body (size-limited) into a `WebhookEvent`. |
| `ReplayGuard` | class | Durable 'seen event' store. `remember` returns False if the event was seen before. |
| `InMemoryReplayGuard` | class | Process-local `ReplayGuard` (tests); apps use a durable unique constraint. |

### `integration_core.storage`

| Name | Kind | Summary |
|---|---|---|
| `ObjectStore` | class | Protocol: tenant-scoped `put(tenant, stream, suffix, max_bytes)`, `open(tenant, key)`, `delete(tenant, key)`. |
| `LocalObjectStore` | class | Filesystem store rooted at `root`; keys are `<tenant>/<uuid><suffix>`. |

### `integration_core.paths`

| Name | Kind | Summary |
|---|---|---|
| `MISSING` | constant | `<object object at 0x7f8022d20db0>` |
| `parse_path` | function | Parse a dotted path (`a.b[0].c`) with a strict grammar; only dict keys and list indexes are ever traversed (no attribute access). |
| `get_path` | function | Read a dotted path from nested dicts/lists (returns `MISSING` if absent). |
| `set_path` | function | Write a dotted path into nested dicts, creating containers. |
| `flatten_paths` | function | Return leaf paths -> values; used to discover source fields from sample records. |
