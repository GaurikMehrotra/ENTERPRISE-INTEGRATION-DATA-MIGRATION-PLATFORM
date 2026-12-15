"""integration_core — reusable enterprise integration foundation.

Public API (stable within a minor version; see docs/architecture/PACKAGE_API.md):

* ``integration_core``              – most-used names re-exported below
* ``integration_core.connectors``   – connector SDK + built-in connectors
* ``integration_core.security``     – credentials, auth providers, encryption, redaction, URL policy
* ``integration_core.mapping``      – mapping specs, transformation registry, mapping engine
* ``integration_core.validation``   – validators and structured issues
* ``integration_core.sync``         – idempotency, retries, cursors, DLQ, conflicts, reconciliation, pipeline
* ``integration_core.webhooks``     – signature verification, event envelope, replay guard
* ``integration_core.observability``– audit events, lifecycle events, logging, metrics hooks
* ``integration_core.storage``      – object-store abstraction
* ``integration_core.authz``        – authorization integration point
* ``integration_core.context``      – tenant + correlation context

Anything prefixed with ``_`` or not listed in a module's ``__all__`` is internal.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _version

from .authz import AccessDenied, Authorizer, Principal, ResourceRef, RoleMatrixAuthorizer, require
from .canonical import (
    CanonicalRecord,
    EntitySchema,
    EntitySchemaRegistry,
    ExternalId,
    Provenance,
    content_hash,
    stable_json,
)
from .connectors import (
    Capability,
    Connector,
    ConnectorKind,
    ConnectorRegistry,
    ConnectorRuntime,
    ConnectorSpec,
    HealthReport,
    HealthStatus,
    RawRecord,
    SourceConnector,
    SourcePage,
    TargetConnector,
    TargetRecord,
    WriteResult,
    default_connector_registry,
    register_connector,
)
from .context import TenantContext, get_correlation_id, new_correlation_id, set_correlation_id, tenant_scope
from .errors import (
    AuthenticationError,
    ConfigurationError,
    ErrorCategory,
    IntegrationError,
    MalformedRecordError,
    PermanentError,
    RateLimitedError,
    SecurityViolation,
    SyncError,
    TransientError,
    classify_exception,
)
from .mapping import FieldMapping, MappingEngine, MappingSpec, TransformRegistry, TransformStep, default_registry
from .sync import (
    ConflictPolicy,
    Cursor,
    IdempotencyStore,
    ReconciliationLedger,
    ReconciliationReport,
    ReplayPolicy,
    RetryPolicy,
    make_idempotency_key,
    retry_async,
)
from .sync.pipeline import (
    PipelineConfig,
    RecordOutcome,
    RecordProcessor,
    RecordState,
    RecordStateStore,
)
from .validation import FieldSpec, Rule, RuleValidator, ValidationIssue, ValidationResult

try:
    __version__ = _version("integration-core")
except PackageNotFoundError:  # pragma: no cover - running from a source checkout
    __version__ = "0.1.1"

API_VERSION = "1"

__all__ = [
    "API_VERSION", "AccessDenied", "AuthenticationError", "Authorizer", "CanonicalRecord", "Capability",
    "ConfigurationError", "ConflictPolicy", "Connector", "ConnectorKind", "ConnectorRegistry", "ConnectorRuntime",
    "ConnectorSpec", "Cursor", "EntitySchema", "EntitySchemaRegistry", "ErrorCategory", "ExternalId",
    "FieldMapping", "FieldSpec", "HealthReport", "HealthStatus", "IdempotencyStore", "IntegrationError",
    "MalformedRecordError", "MappingEngine", "MappingSpec", "PermanentError", "PipelineConfig", "Principal",
    "Provenance", "RateLimitedError", "RawRecord", "ReconciliationLedger", "ReconciliationReport", "RecordOutcome",
    "RecordProcessor", "RecordState", "RecordStateStore", "ReplayPolicy", "ResourceRef", "RetryPolicy",
    "RoleMatrixAuthorizer", "Rule", "RuleValidator", "SecurityViolation", "SourceConnector", "SourcePage",
    "SyncError", "TargetConnector", "TargetRecord", "TenantContext", "TransformRegistry", "TransformStep",
    "TransientError", "ValidationIssue", "ValidationResult", "WriteResult", "__version__", "classify_exception",
    "content_hash", "default_connector_registry", "default_registry", "get_correlation_id", "make_idempotency_key",
    "new_correlation_id", "register_connector", "require", "retry_async", "set_correlation_id", "stable_json",
    "tenant_scope",
]
