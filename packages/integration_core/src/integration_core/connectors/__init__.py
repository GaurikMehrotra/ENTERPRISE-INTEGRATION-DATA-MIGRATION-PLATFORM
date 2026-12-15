"""Connector SDK: contracts, lifecycle, registry, pagination and built-in connectors."""

from . import builtin
from .base import (
    AuthType,
    Capability,
    Connector,
    ConnectorKind,
    ConnectorRuntime,
    ConnectorSpec,
    EntityDescriptor,
    FieldDescriptor,
    HealthReport,
    HealthStatus,
    RawRecord,
    SourceConnector,
    SourcePage,
    TargetConnector,
    TargetRecord,
    WriteResult,
)
from .http import HttpConnectorMixin
from .pagination import NoPagination, OffsetPagination, PageNumberPagination, PaginationStrategy, TokenPagination
from .registry import ENTRY_POINT_GROUP, ConnectorRegistry, default_connector_registry, register_connector

__all__ = [
    "ENTRY_POINT_GROUP", "AuthType", "Capability", "Connector", "ConnectorKind", "ConnectorRegistry",
    "ConnectorRuntime", "ConnectorSpec", "EntityDescriptor", "FieldDescriptor", "HealthReport", "HealthStatus",
    "HttpConnectorMixin", "NoPagination", "OffsetPagination", "PageNumberPagination", "PaginationStrategy",
    "RawRecord", "SourceConnector", "SourcePage", "TargetConnector", "TargetRecord", "TokenPagination",
    "WriteResult", "builtin", "default_connector_registry", "register_connector",
]
