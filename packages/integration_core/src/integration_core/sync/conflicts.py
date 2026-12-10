"""Conflict detection and explicit, configurable resolution policies.

Three-way comparison: ``baseline`` is what we last wrote to the target (persisted by the
application). A field conflicts when *both* sides changed it since the baseline and the
values now differ. Without a baseline, any differing field on an existing target record
that the source would overwrite is treated as a conflict (we never silently overwrite).
"""

from __future__ import annotations

import copy
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..paths import MISSING, get_path, set_path


class ConflictPolicy(StrEnum):
    SOURCE_WINS = "source_wins"
    TARGET_WINS = "target_wins"
    NEWEST_WINS = "newest_wins"
    MANUAL = "manual"


class FieldConflict(BaseModel):
    field: str
    source_value: Any = None
    target_value: Any = None
    baseline_value: Any = None


class ConflictDecision(BaseModel):
    action: Literal["write", "skip", "manual"]
    payload: dict[str, Any]          # what to write when action == "write"
    conflicts: list[FieldConflict] = Field(default_factory=list)
    policy_applied: dict[str, str] = Field(default_factory=dict)  # field -> policy
    reason: str = ""


def _norm(v: Any) -> Any:
    if v is MISSING:
        return None
    if isinstance(v, str):
        return v.strip()
    return v


def _same(a: dict[str, Any], b: dict[str, Any], fields: list[str]) -> bool:
    return all(_norm(get_path(a, f)) == _norm(get_path(b, f)) for f in fields)


def detect_conflicts(source: dict[str, Any], target: dict[str, Any], fields: list[str],
                     baseline: dict[str, Any] | None) -> list[FieldConflict]:
    out: list[FieldConflict] = []
    for f in fields:
        s = _norm(get_path(source, f))
        t = _norm(get_path(target, f))
        if s == t or t is None:
            continue
        if baseline is not None:
            b = _norm(get_path(baseline, f))
            target_changed = t != b
            source_changed = s != b
            if not (target_changed and source_changed):
                continue
            out.append(FieldConflict(field=f, source_value=s, target_value=t, baseline_value=b))
        else:
            out.append(FieldConflict(field=f, source_value=s, target_value=t))
    return out


def resolve_conflicts(
    *, source: dict[str, Any], target: dict[str, Any] | None, fields: list[str],
    baseline: dict[str, Any] | None, policy: ConflictPolicy,
    field_policies: dict[str, ConflictPolicy] | None = None,
    source_updated_at: datetime | None = None, target_updated_at: datetime | None = None,
) -> ConflictDecision:
    """Apply record-level policy with optional per-field overrides."""
    if target is None:
        return ConflictDecision(action="write", payload=source, reason="target record does not exist")
    conflicts = detect_conflicts(source, target, fields, baseline)
    if not conflicts:
        # Only source-side changes (or none): safe to write source values. Target-only
        # changes to other fields are preserved by writing merged values.
        merged = copy.deepcopy(source)
        for f in fields:
            sv = get_path(source, f)
            tv = get_path(target, f)
            bv = get_path(baseline, f) if baseline else MISSING
            if baseline is not None and _norm(sv) == _norm(bv) and _norm(tv) != _norm(bv) and tv is not MISSING:
                set_path(merged, f, tv)  # target changed, source didn't: keep target value
        if _same(merged, target, fields):
            return ConflictDecision(action="skip", payload=merged, reason="target already up to date")
        return ConflictDecision(action="write", payload=merged, reason="no conflicting changes")

    field_policies = field_policies or {}
    merged = copy.deepcopy(source)
    applied: dict[str, str] = {}
    manual: list[FieldConflict] = []
    for c in conflicts:
        p = field_policies.get(c.field, policy)
        if p == ConflictPolicy.NEWEST_WINS:
            if source_updated_at is None or target_updated_at is None:
                p = ConflictPolicy.MANUAL  # cannot decide without trustworthy timestamps
            else:
                p = ConflictPolicy.SOURCE_WINS if source_updated_at >= target_updated_at else ConflictPolicy.TARGET_WINS
        applied[c.field] = p.value
        if p == ConflictPolicy.SOURCE_WINS:
            set_path(merged, c.field, c.source_value)
        elif p == ConflictPolicy.TARGET_WINS:
            set_path(merged, c.field, c.target_value)
        else:
            manual.append(c)
    if manual:
        return ConflictDecision(action="manual", payload=merged, conflicts=conflicts, policy_applied=applied,
                                reason=f"{len(manual)} field(s) require manual resolution")
    if _same(merged, target, fields):
        return ConflictDecision(action="skip", payload=merged, conflicts=conflicts, policy_applied=applied,
                                reason="target values retained by policy")
    return ConflictDecision(action="write", payload=merged, conflicts=conflicts, policy_applied=applied,
                            reason="conflicts resolved by policy")
