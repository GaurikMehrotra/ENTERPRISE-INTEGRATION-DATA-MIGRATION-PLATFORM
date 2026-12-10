# Project 2 Integration Map

How each requirement of **Project 2 (AI-assisted Invoice-to-Payment Operations Agent)** maps to `integration-core`,
what Project 2 must build itself, and where Project 1 has a reference implementation. The import paths are exact.
Examples are in `PROJECT2_REUSE_GUIDE.md`.

| Project 2 requirement | Core component | Exact imports | Project 2 builds | Project 1 reference |
|---|---|---|---|---|
| Finance-system connectivity (ERP, AP ledger, banking *read* APIs) | Connector SDK + built-in REST/SQL/file connectors | `integration_core.connectors`: `SourceConnector`, `TargetConnector`, `ConnectorSpec`, `ConnectorRuntime`, `ConnectorRegistry`, `HttpConnectorMixin`, pagination strategies; `integration_core.connectors.builtin`: `RestSourceConnector`, `RestTargetConnector`, `SqliteSourceConnector`, `CsvSourceConnector` | System-specific connector subclasses or configs; entry-point registration | `backend/eip/services/connectors.py` (`open_connector`) |
| Finance API authentication | Credential providers | `integration_core.security`: `ApiKeyCredential`, `OAuth2ClientCredentials`, `OAuth2RefreshToken`, `BasicCredential`, `CredentialRef`, `CredentialResolver`, `build_auth_provider`, `FernetEncryptionProvider` | Credential vault tables, key management, rotation UI | `backend/eip/services/credentials.py` |
| Supplier and PO normalization | Canonical data envelopes | `integration_core`: `CanonicalRecord`, `ExternalId`, `Provenance`, `EntitySchema`, `EntitySchemaRegistry`, `content_hash` | `supplier` / `purchase_order` / `invoice` **entity schemas as configuration** | `entity_definitions` table + `/api/v1/entities` |
| Finance-system field mapping | Mapping engine | `integration_core`: `MappingSpec`, `FieldMapping`, `TransformStep`, `MappingEngine`; `integration_core.mapping`: `default_registry`, `TransformRegistry` | Mapping specs per finance system; versioned storage | `backend/eip/services/mappings.py`, mapping editor UI |
| Input validation interfaces | Validation framework | `integration_core`: `FieldSpec`, `Rule`, `RuleValidator`, `ValidationIssue`; `integration_core.validation`: `PydanticModelValidator`, `JsonSchemaValidator`, `CompositeValidator` | AP-specific Pydantic models; business validation (tax, totals) **outside** the core | Quarantine with field-level reasons |
| Invoice-related downstream synchronization | Sync primitives | `integration_core`: `RecordProcessor`, `PipelineConfig`, `RecordOutcome`, `RecordState`, `RecordStateStore`, `Cursor`; `integration_core.sync`: `CursorStore`, `chunked` | Job orchestration, DB-backed stores, transaction boundaries | `backend/eip/services/runner.py`, `backend/eip/worker.py` |
| Duplicate delivery protection | Idempotency framework | `integration_core`: `make_idempotency_key`, `IdempotencyStore`; `integration_core.sync`: `BatchDeduplicator` | Durable idempotency table; **duplicate-invoice decision rules (domain)** | `DbIdempotencyStore` (`idempotency_records`, unique key) |
| Failed finance-system updates | Retry + DLQ framework | `integration_core`: `retry_async`, `RetryPolicy`, `ReplayPolicy`, `classify_exception`, `ErrorCategory`; `integration_core.sync`: `DeadLetter`, `DeadLetterSink`, `TimeoutPolicy` | DLQ tables, replay workflow, operator UI | `/api/v1/dead-letters`, `/api/v1/quarantine` |
| Integration history | Audit interfaces | `integration_core.observability`: `AuditEvent`, `AuditSink`, `LifecycleEvent`, `EventListener` | Append-only audit store, retention | `backend/eip/audit.py` (`DbAuditSink`), migration `0002` (immutability trigger) |
| Multi-tenant finance integrations | Tenant context + authz | `integration_core`: `TenantContext`, `tenant_scope`, `Principal`, `ResourceRef`, `Authorizer`, `require`, `RoleMatrixAuthorizer` | Users and orgs, roles, separation-of-duties policies (domain), DB RLS | `backend/eip/deps.py`, `backend/eip/rbac.py`, RLS policies |
| External API rate limits | Rate-limit and backoff | `integration_core`: `RateLimitedError`, `RetryPolicy` (Retry-After aware); `integration_core.sync`: `TokenBucket`, `parse_retry_after` | Per-connector limits in config | REST connectors' `rate_limit_per_second`, demo CRM 429 simulation |
| Finance-system reconciliation | Reconciliation framework | `integration_core`: `ReconciliationLedger`, `ReconciliationReport`; `integration_core.sync`: `Discrepancy` | AP-specific reconciliation views (e.g. paid vs. posted) | `backend/eip/services/reconciliation.py`, CSV/JSON export |
| Incoming event processing | Webhook ingestion | `integration_core.webhooks`: `verify_signature`, `sign_payload`, `parse_event`, `WebhookEvent`, `ReplayGuard`; `integration_core.connectors.builtin`: `WebhookSourceConnector` | Public endpoint, event storage with a unique `(source, event_id)` | `backend/eip/routers/webhooks.py`, `backend/eip/services/webhooks.py` |
| Safe outbound calls | URL security | `integration_core.security`: `UrlPolicy`, `build_guarded_client`, `validate_url`, `redact` | Production policy (no private exceptions) | `backend/eip/config.py` (dev allow-list refused outside development) |
| Observability | Metrics/logging hooks | `integration_core.observability`: `MetricsHook`, `configure_json_logging`, `JsonFormatter`; `integration_core`: `new_correlation_id`, `get_correlation_id` | Prometheus/OTel bridge | `backend/eip/metrics.py`, correlation middleware in `backend/eip/main.py` |

## Owned exclusively by Project 2 (never in the core)

- Invoice document extraction.
- Invoice arithmetic and tax calculations.
- Supplier verification business rules.
- Purchase-order matching.
- Goods-receipt matching.
- Duplicate-invoice decision rules.
- Approval policies.
- Separation of duties.
- Workflow transitions.
- Payment instruction authorization.

> The core provides **no payment execution capability** and must never gain one. If Project 2 sends payment
> instructions to a bank or ERP, the connector for that system lives in Project 2. It may only be invoked after
> Project 2's approval and separation-of-duties checks. It records an audit event for every instruction. Project 2
> still uses the core's idempotency keys, retry and audit interfaces.

## Typical Project 2 data flow using the core

```
Finance system (supplier/PO master data) ──RestSourceConnector──► RecordProcessor ──► Project 2 DB (supplier, PO)
          ▲                                     │ mapping + validation + idempotency
          │                                     ▼
Invoice email/upload ─► [P2: AI extraction] ─► CanonicalRecord(invoice) ─► [P2: matching, approvals] ─┐
                                                                                                      │
ERP/AP ledger ◄──TargetConnector.upsert (idempotency key, retry, DLQ)◄── [P2: approved posting] ◄─────┘
Inbound status webhooks ─► verify_signature/parse_event ─► RecordProcessor ─► Project 2 state updates
Reconciliation: ReconciliationLedger over posted vs. confirmed records · Audit: AuditSink for every step
```
