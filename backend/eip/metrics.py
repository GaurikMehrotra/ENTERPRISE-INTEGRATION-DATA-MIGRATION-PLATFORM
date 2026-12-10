"""Prometheus metrics + integration_core MetricsHook adapter."""

from __future__ import annotations

from prometheus_client import Counter, Histogram

HTTP_REQUESTS = Counter("eip_http_requests_total", "API requests", ["method", "route", "status"])
HTTP_LATENCY = Histogram("eip_http_request_seconds", "API latency", ["method", "route"])
RECORDS = Counter("eip_records_processed_total", "Records processed by outcome", ["status"])
JOBS = Counter("eip_jobs_finished_total", "Jobs finished by status", ["status"])
RETRIES = Counter("eip_retries_total", "Retry attempts", ["category"])
RATE_LIMITED = Counter("eip_rate_limited_total", "Remote rate-limit responses", ["connector"])
CONNECTOR_HTTP = Counter("eip_connector_http_requests_total", "Connector HTTP requests", ["connector", "status"])
BATCH_SECONDS = Histogram("eip_batch_seconds", "Batch processing time")
WEBHOOKS = Counter("eip_webhooks_total", "Inbound webhooks", ["result"])


class PrometheusMetricsHook:
    """Maps integration_core metric names to Prometheus collectors."""

    def increment(self, name: str, value: float = 1.0, **labels: str) -> None:
        if name == "records_processed_total":
            RECORDS.labels(labels.get("status", "unknown")).inc(value)
        elif name == "connector_rate_limited_total":
            RATE_LIMITED.labels(labels.get("connector", "unknown")).inc(value)
        elif name == "connector_http_requests_total":
            CONNECTOR_HTTP.labels(labels.get("connector", "unknown"), labels.get("status", "")).inc(value)

    def observe(self, name: str, value: float, **labels: str) -> None:
        if name == "batch_seconds":
            BATCH_SECONDS.observe(value)
