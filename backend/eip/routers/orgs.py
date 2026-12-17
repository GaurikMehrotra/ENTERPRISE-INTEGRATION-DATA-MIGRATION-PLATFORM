"""Organizations, memberships, roles, settings and demo workspace controls."""

from __future__ import annotations

import re
import secrets
import uuid
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select

from .. import models as m
from ..api_errors import APIError, bad_request, conflict, forbidden, not_found
from ..audit import audit
from ..clientip import client_ip
from ..db import bind_org
from ..deps import DB, CurrentUser, Org, Perm
from ..rbac import PERMISSIONS, ROLE_RANK, ROLES, permissions_for
from ..services import demo as demo_svc

router = APIRouter(tags=["organizations"])


class OrgIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    load_demo: bool = False


class SettingsIn(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    max_concurrent_jobs: int | None = Field(default=None, ge=1, le=20)
    default_batch_size: int | None = Field(default=None, ge=1, le=1000)
    default_max_attempts: int | None = Field(default=None, ge=1, le=10)


class MemberIn(BaseModel):
    email: EmailStr
    role: str = Field(pattern="^(owner|admin|operator|viewer)$")


class RoleIn(BaseModel):
    role: str = Field(pattern="^(owner|admin|operator|viewer)$")


def _slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "org"
    return f"{base}-{secrets.token_hex(3)}"


def _org_out(o: m.Organization, role: str | None = None) -> dict[str, Any]:
    return {"id": str(o.id), "name": o.name, "slug": o.slug, "settings": o.settings, "is_demo": o.is_demo,
            "created_at": o.created_at.isoformat(), "role": role,
            "permissions": permissions_for(role) if role else []}


@router.get("/orgs")
async def list_orgs(user: CurrentUser, db: DB) -> list[dict[str, Any]]:
    mems = (await db.execute(select(m.Membership).where(m.Membership.user_id == user.id))).scalars().all()
    return [_org_out(x.organization, x.role) for x in mems]


@router.post("/orgs", status_code=201)
async def create_org(body: OrgIn, request: Request, user: CurrentUser, db: DB) -> dict[str, Any]:
    count = (await db.execute(select(func.count()).select_from(m.Membership).where(
        m.Membership.user_id == user.id, m.Membership.role == "owner"))).scalar_one()
    if count >= 10:
        raise conflict("You already own the maximum number of organizations")
    org = m.Organization(name=body.name.strip(), slug=_slug(body.name),
                        settings={"max_concurrent_jobs": 3, "default_batch_size": 50, "default_max_attempts": 4})
    db.add(org)
    await db.flush()
    db.add(m.Membership(org_id=org.id, user_id=user.id, role="owner"))
    await db.commit()
    bind_org(db, org.id)
    ip = client_ip(request, None)
    await audit(db, org_id=org.id, actor_id=user.id, actor_label=user.email, ip=ip, action="org.created",
                resource_type="organization", resource_id=org.id)
    if body.load_demo:
        await demo_svc.setup_demo(db, org, user, ip)
    await db.commit()
    return _org_out(org, "owner")


@router.get("/org")
async def get_org(ctx: Org) -> dict[str, Any]:
    return _org_out(ctx.org, ctx.role)


@router.patch("/org")
async def update_org(body: SettingsIn, ctx: Perm("org.settings")) -> dict[str, Any]:
    org = await ctx.db.get(m.Organization, ctx.org_id)
    changes = body.model_dump(exclude_none=True)
    if "name" in changes:
        org.name = changes.pop("name")
    org.settings = {**(org.settings or {}), **changes}
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="org.settings_updated", resource_type="organization", resource_id=org.id,
                details=body.model_dump(exclude_none=True))
    await ctx.db.commit()
    return _org_out(org, ctx.role)


@router.get("/roles")
async def roles() -> dict[str, Any]:
    return {"roles": [{"name": r, "permissions": permissions_for(r)} for r in ROLES], "permissions": PERMISSIONS}


@router.get("/org/members")
async def members(ctx: Perm("members.read")) -> list[dict[str, Any]]:
    rows = (await ctx.db.execute(select(m.Membership).where(m.Membership.org_id == ctx.org_id)
                                 .order_by(m.Membership.created_at))).scalars().all()
    return [{"id": str(x.id), "user_id": str(x.user_id), "email": x.user.email, "full_name": x.user.full_name,
             "role": x.role, "created_at": x.created_at.isoformat(),
             "last_login_at": x.user.last_login_at.isoformat() if x.user.last_login_at else None} for x in rows]


def _check_role_change(ctx: Any, new_role: str, current: str | None = None) -> None:
    if (new_role == "owner" or current == "owner") and ctx.role != "owner":
        raise forbidden("Only owners can grant or remove the owner role")
    if ROLE_RANK[new_role] > ROLE_RANK[ctx.role]:
        raise forbidden("You cannot grant a role higher than your own")


@router.post("/org/members", status_code=201)
async def add_member(body: MemberIn, ctx: Perm("members.manage")) -> dict[str, Any]:
    _check_role_change(ctx, body.role)
    user = (await ctx.db.execute(select(m.User).where(func.lower(m.User.email) == body.email.lower()))).scalar_one_or_none()
    if user is None:
        raise not_found("User (they must register first)")
    exists = (await ctx.db.execute(select(m.Membership).where(m.Membership.org_id == ctx.org_id,
                                                              m.Membership.user_id == user.id))).scalar_one_or_none()
    if exists:
        raise conflict("User is already a member")
    mem = m.Membership(org_id=ctx.org_id, user_id=user.id, role=body.role)
    ctx.db.add(mem)
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="member.added", resource_type="membership", resource_id=user.id,
                details={"email": user.email, "role": body.role})
    await ctx.db.commit()
    return {"id": str(mem.id), "email": user.email, "role": body.role}


async def _owner_count(ctx: Any) -> int:
    return (await ctx.db.execute(select(func.count()).select_from(m.Membership).where(
        m.Membership.org_id == ctx.org_id, m.Membership.role == "owner"))).scalar_one()


@router.patch("/org/members/{member_id}")
async def change_role(member_id: uuid.UUID, body: RoleIn, ctx: Perm("members.manage")) -> dict[str, Any]:
    mem = (await ctx.db.execute(select(m.Membership).where(m.Membership.id == member_id,
                                                           m.Membership.org_id == ctx.org_id))).scalar_one_or_none()
    if mem is None:
        raise not_found("Member")
    _check_role_change(ctx, body.role, mem.role)
    if mem.role == "owner" and body.role != "owner" and await _owner_count(ctx) <= 1:
        raise conflict("An organization must keep at least one owner")
    old = mem.role
    mem.role = body.role
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="member.role_changed", resource_type="membership", resource_id=mem.user_id,
                details={"from": old, "to": body.role})
    await ctx.db.commit()
    return {"id": str(mem.id), "role": mem.role}


@router.delete("/org/members/{member_id}", status_code=204)
async def remove_member(member_id: uuid.UUID, ctx: Perm("members.manage")) -> None:
    mem = (await ctx.db.execute(select(m.Membership).where(m.Membership.id == member_id,
                                                           m.Membership.org_id == ctx.org_id))).scalar_one_or_none()
    if mem is None:
        raise not_found("Member")
    if mem.role == "owner":
        if ctx.role != "owner":
            raise forbidden("Only owners can remove owners")
        if await _owner_count(ctx) <= 1:
            raise conflict("An organization must keep at least one owner")
    await ctx.db.delete(mem)
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="member.removed", resource_type="membership", resource_id=mem.user_id)
    await ctx.db.commit()


# ------------------------------------------------------------------ demo workspace controls
@router.post("/org/demo", status_code=201)
async def create_demo(ctx: Perm("demo.manage")) -> dict[str, Any]:
    out = await demo_svc.setup_demo(ctx.db, await ctx.db.get(m.Organization, ctx.org_id), ctx.user, ctx.ip)
    await ctx.db.commit()
    return out


class ChaosIn(BaseModel):
    rate_limit_every: int | None = Field(default=None, ge=0, le=100)
    flaky_outage: bool | None = None
    retry_after_seconds: int | None = Field(default=None, ge=0, le=10)


@router.get("/org/demo/target")
async def demo_target_state(ctx: Perm("ops.read")) -> dict[str, Any]:
    _require_demo(ctx)
    try:
        return await demo_svc.demo_chaos()
    except Exception:  # noqa: BLE001
        raise APIError(503, "demo_unavailable", "Demo systems service is not running (port 8100)") from None


@router.post("/org/demo/target")
async def demo_target_chaos(body: ChaosIn, ctx: Perm("demo.manage")) -> dict[str, Any]:
    _require_demo(ctx)
    try:
        out = await demo_svc.demo_chaos(body.model_dump(exclude_none=True))
    except Exception:  # noqa: BLE001
        raise APIError(503, "demo_unavailable", "Demo systems service is not running (port 8100)") from None
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="demo.target_simulation_changed", resource_type="organization", resource_id=ctx.org_id,
                details=body.model_dump(exclude_none=True))
    await ctx.db.commit()
    return out


class EditIn(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    changes: dict[str, Any]


@router.post("/org/demo/target/edit")
async def demo_target_edit(body: EditIn, ctx: Perm("demo.manage")) -> dict[str, Any]:
    """Simulate a CRM user editing a record so the next sync detects a conflict."""
    _require_demo(ctx)
    if not body.changes or len(body.changes) > 10:
        raise bad_request("Provide 1-10 field changes")
    try:
        out = await demo_svc.simulate_crm_edit(body.key, body.changes)
    except Exception:  # noqa: BLE001
        raise APIError(404, "not_found", "Record not found in the demo CRM") from None
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="demo.target_record_edited", resource_type="target_record", resource_id=body.key,
                details={"fields": list(body.changes)})
    await ctx.db.commit()
    return out


def _require_demo(ctx: Any) -> None:
    if not ctx.org.is_demo:
        raise forbidden("Demo controls are only available in demo workspaces")
