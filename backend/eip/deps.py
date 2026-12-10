"""FastAPI dependencies: authentication, tenant binding, permission checks."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated, Callable

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from integration_core import TenantContext, get_correlation_id

from . import models as m
from .api_errors import APIError, forbidden
from .config import get_settings
from .db import bind_org, get_db
from .ratelimit import enforce
from .rbac import role_allows
from .security import decode_access_token

DB = Annotated[AsyncSession, Depends(get_db)]


async def current_user(request: Request, db: DB, authorization: str | None = Header(default=None)) -> m.User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise APIError(401, "unauthenticated", "Authentication required")
    uid = decode_access_token(authorization[7:].strip())
    if uid is None:
        raise APIError(401, "unauthenticated", "Session expired or invalid")
    user = await db.get(m.User, uid)
    if user is None or not user.is_active:
        raise APIError(401, "unauthenticated", "Account unavailable")
    await enforce(f"user:{uid}", get_settings().api_rate_limit_per_minute)
    request.state.user_id = str(uid)
    return user


CurrentUser = Annotated[m.User, Depends(current_user)]


@dataclass
class OrgCtx:
    db: AsyncSession
    user: m.User
    org: m.Organization
    role: str
    ip: str | None

    @property
    def org_id(self) -> uuid.UUID:
        return self.org.id

    @property
    def tenant(self) -> TenantContext:
        return TenantContext(tenant_id=str(self.org.id), actor_id=str(self.user.id),
                             correlation_id=get_correlation_id() or uuid.uuid4().hex)

    def can(self, perm: str) -> bool:
        return role_allows(self.role, perm)

    def require(self, perm: str) -> None:
        if not self.can(perm):
            raise forbidden()


async def org_context(request: Request, user: CurrentUser, db: DB,
                      x_org_id: str | None = Header(default=None)) -> OrgCtx:
    """Resolve the active organization from X-Org-Id and verify membership. Binds RLS tenant."""
    if not x_org_id:
        raise APIError(400, "org_required", "X-Org-Id header is required")
    try:
        org_id = uuid.UUID(x_org_id)
    except ValueError:
        raise APIError(400, "org_required", "X-Org-Id must be a UUID") from None
    mem = (await db.execute(select(m.Membership).where(m.Membership.org_id == org_id,
                                                       m.Membership.user_id == user.id))).scalar_one_or_none()
    if mem is None:
        # Same response as a non-existent org: do not reveal other tenants.
        raise APIError(404, "not_found", "Organization not found")
    await db.commit()          # end the membership-lookup transaction ...
    bind_org(db, org_id)       # ... so the next one starts with the tenant bound for RLS
    request.state.org_id = str(org_id)
    return OrgCtx(db=db, user=user, org=mem.organization, role=mem.role,
                  ip=request.client.host if request.client else None)


Org = Annotated[OrgCtx, Depends(org_context)]


def require(perm: str) -> Callable[[OrgCtx], OrgCtx]:
    async def dep(ctx: Org) -> OrgCtx:
        ctx.require(perm)
        return ctx

    return dep


def Perm(perm: str):  # noqa: N802 - reads like a type in signatures
    return Annotated[OrgCtx, Depends(require(perm))]


async def get_scoped(ctx: OrgCtx, model: type, obj_id: uuid.UUID, what: str):  # noqa: ANN201
    """Fetch a tenant-owned object, enforcing org ownership in the query (and via RLS)."""
    obj = (await ctx.db.execute(select(model).where(model.id == obj_id, model.org_id == ctx.org_id))).scalar_one_or_none()
    if obj is None:
        raise APIError(404, "not_found", f"{what} not found")
    return obj
