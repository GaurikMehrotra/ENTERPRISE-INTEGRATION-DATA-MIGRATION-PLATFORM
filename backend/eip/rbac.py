"""Roles and permissions (code-defined matrix, enforced on every endpoint)."""

from __future__ import annotations

from integration_core.authz import RoleMatrixAuthorizer

ROLES = ("owner", "admin", "operator", "viewer")
ROLE_RANK = {"viewer": 0, "operator": 1, "admin": 2, "owner": 3}

VIEW = {
    "org.read", "connectors.read", "mappings.read", "entities.read", "jobs.read", "records.read",
    "quarantine.read", "dlq.read", "conflicts.read", "reconciliation.read", "ops.read", "webhooks.read",
}
OPERATE = VIEW | {
    "jobs.create", "jobs.cancel", "dlq.replay", "dlq.discard", "quarantine.reprocess", "quarantine.discard",
    "conflicts.resolve", "reconciliation.create", "reconciliation.export", "connectors.test", "mappings.preview",
    "files.upload", "webhooks.test",
}
ADMIN = OPERATE | {
    "connectors.write", "credentials.read", "credentials.write", "mappings.write", "entities.write",
    "webhooks.write", "members.read", "members.manage", "audit.read", "org.settings", "demo.manage",
}
OWNER = {"*"}

MATRIX: dict[str, set[str]] = {"viewer": VIEW, "operator": OPERATE, "admin": ADMIN, "owner": OWNER}
PERMISSIONS = sorted(ADMIN | {"org.delete", "members.manage_owners"})

authorizer = RoleMatrixAuthorizer(MATRIX)


def role_allows(role: str, permission: str) -> bool:
    allowed = MATRIX.get(role, set())
    return "*" in allowed or permission in allowed


def permissions_for(role: str) -> list[str]:
    return PERMISSIONS if role == "owner" else sorted(MATRIX.get(role, set()))
