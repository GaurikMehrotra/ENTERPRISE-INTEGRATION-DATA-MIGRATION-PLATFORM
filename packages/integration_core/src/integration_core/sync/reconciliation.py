"""Reconciliation: account for every source record and compare against the target."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

RecordDisposition = Literal[
    "created", "updated", "unchanged", "duplicate", "stale", "quarantined", "dead_lettered", "conflict",
    "pending", "cancelled",
]


class Discrepancy(BaseModel):
    external_id: str
    kind: Literal["missing_in_target", "content_mismatch", "unaccounted", "unexpected_in_target"]
    detail: str = ""
    expected_hash: str | None = None
    actual_hash: str | None = None


class ReconciliationReport(BaseModel):
    scope: str                              # e.g. job id
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source_total: int = 0
    dispositions: dict[str, int] = Field(default_factory=dict)
    accounted: int = 0
    target_checked: int = 0
    target_matched: int = 0
    discrepancies: list[Discrepancy] = Field(default_factory=list)

    @property
    def balanced(self) -> bool:
        return self.accounted == self.source_total and not self.discrepancies

    def summary(self) -> dict[str, Any]:
        d = self.model_dump(mode="json", exclude={"discrepancies"})
        d["balanced"] = self.balanced
        d["discrepancy_count"] = len(self.discrepancies)
        by_kind: dict[str, int] = {}
        for x in self.discrepancies:
            by_kind[x.kind] = by_kind.get(x.kind, 0) + 1
        d["discrepancies_by_kind"] = by_kind
        return d

    def to_json(self) -> str:
        d = self.summary()
        d["discrepancies"] = [x.model_dump() for x in self.discrepancies]
        return json.dumps(d, indent=2, default=str)

    def to_csv(self) -> str:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["section", "key", "value", "detail"])
        for k in ("scope", "generated_at", "source_total", "accounted", "target_checked", "target_matched"):
            w.writerow(["summary", k, getattr(self, k), ""])
        w.writerow(["summary", "balanced", self.balanced, ""])
        for k, v in sorted(self.dispositions.items()):
            w.writerow(["disposition", k, v, ""])
        for x in self.discrepancies:
            w.writerow(["discrepancy", x.external_id, x.kind, _csv_safe(x.detail)])
        return buf.getvalue()


def _csv_safe(s: str) -> str:
    """Neutralise spreadsheet formula injection."""
    return "'" + s if s and s[0] in "=+-@\t\r" else s


class ReconciliationLedger:
    """Build a report from per-record dispositions plus target verification results."""

    def __init__(self, scope: str, source_total: int | None = None) -> None:
        self.report = ReconciliationReport(scope=scope)
        self._declared_total = source_total
        self._ids: dict[str, str] = {}

    def record(self, external_id: str, disposition: RecordDisposition) -> None:
        self._ids[external_id + f"#{len(self._ids)}"] = disposition
        self.report.dispositions[disposition] = self.report.dispositions.get(disposition, 0) + 1

    def verify_target(self, external_id: str, expected_hash: str | None, actual: dict[str, Any] | None,
                      actual_hash: str | None) -> None:
        self.report.target_checked += 1
        if actual is None:
            self.report.discrepancies.append(Discrepancy(external_id=external_id, kind="missing_in_target",
                                                         detail="Record reported as written but not found in target",
                                                         expected_hash=expected_hash))
        elif expected_hash and actual_hash and expected_hash != actual_hash:
            self.report.discrepancies.append(Discrepancy(external_id=external_id, kind="content_mismatch",
                                                         detail="Target content differs from last synced payload",
                                                         expected_hash=expected_hash, actual_hash=actual_hash))
        else:
            self.report.target_matched += 1

    def finish(self) -> ReconciliationReport:
        accounted = sum(v for k, v in self.report.dispositions.items() if k not in ("pending",))
        self.report.accounted = accounted
        self.report.source_total = self._declared_total if self._declared_total is not None else sum(
            self.report.dispositions.values())
        missing = self.report.source_total - accounted
        if missing > 0:
            self.report.discrepancies.append(Discrepancy(external_id="*", kind="unaccounted",
                                                         detail=f"{missing} source record(s) have no final disposition"))
        return self.report
