"""Built-in connectors. Importing this module registers them in the default registry."""

from .csv_source import CsvSourceConfig, CsvSourceConnector, sniff_csv
from .rest import (
    DemoCrmTargetConnector,
    DemoTargetConfig,
    RestEndpoint,
    RestSourceConfig,
    RestSourceConnector,
    RestTargetConfig,
    RestTargetConnector,
    RestTargetEntity,
)
from .sqlite_source import SqliteSourceConfig, SqliteSourceConnector, SqlTableSpec
from .webhook_source import WebhookSourceConfig, WebhookSourceConnector

__all__ = [
    "CsvSourceConfig", "CsvSourceConnector", "DemoCrmTargetConnector", "DemoTargetConfig", "RestEndpoint",
    "RestSourceConfig", "RestSourceConnector", "RestTargetConfig", "RestTargetConnector", "RestTargetEntity",
    "SqlTableSpec", "SqliteSourceConfig", "SqliteSourceConnector", "WebhookSourceConfig",
    "WebhookSourceConnector", "sniff_csv",
]
