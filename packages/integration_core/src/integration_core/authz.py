"""Authorization integration point. The core never decides policy; it asks an Authorizer."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel

from .errors import ErrorCategory, IntegrationError


class Principal(BaseModel):
    id: str
    tenant_id: str
    roles: frozenset[str] = frozenset()
    kind: str = "user"   # user | service | webhook


class ResourceRef(BaseModel):
    type: str
    id: str | None = None
    tenant_id: str


class AccessDenied(IntegrationError):
    category = ErrorCategory.AUTHORIZATION


@runtime_checkable
class Authorizer(Protocol):
    def is_allowed(self, principal: Principal, action: str, resource: ResourceRef) -> bool: ...


def require(authorizer: Authorizer, principal: Principal, action: str, resource: ResourceRef) -> None:
    """Deny by default; always deny cross-tenant access regardless of the authorizer."""
    if principal.tenant_id != resource.tenant_id or not authorizer.is_allowed(principal, action, resource):
        raise AccessDenied(f"Not permitted to {action} {resource.type}")


class RoleMatrixAuthorizer:
    """Simple role -> allowed actions matrix (supports '*' and 'prefix.*' wildcards)."""

    def __init__(self, matrix: dict[str, set[str]]) -> None:
        self.matrix = matrix

    def is_allowed(self, principal: Principal, action: str, resource: ResourceRef) -> bool:
        for role in principal.roles:
            for allowed in self.matrix.get(role, set()):
                if allowed == "*" or allowed == action or (allowed.endswith(".*") and action.startswith(allowed[:-1])):
                    return True
        return False

__all__ = [
    "Principal",
    "ResourceRef",
    "AccessDenied",
    "Authorizer",
    "require",
    "RoleMatrixAuthorizer",
]
