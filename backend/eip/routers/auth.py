"""Authentication: registration, login, refresh-token rotation, logout, profile."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Cookie, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select, update

from .. import models as m
from ..api_errors import APIError, bad_request
from ..audit import audit
from ..clientip import client_ip
from ..config import get_settings
from ..deps import DB, CurrentUser
from ..ratelimit import enforce
from ..security import (
    create_access_token,
    dummy_verify,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    password_problems,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])
REFRESH_COOKIE = "eip_refresh"
MAX_FAILED = 5
LOCK_MINUTES = 15


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    full_name: str = Field(min_length=1, max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth token type name, not a secret
    expires_in: int
    user: dict


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


def _user_out(u: m.User) -> dict:
    return {"id": str(u.id), "email": u.email, "full_name": u.full_name,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None}


async def _issue(db, response: Response, user: m.User, family: uuid.UUID | None = None) -> TokenOut:
    s = get_settings()
    raw, h = new_refresh_token()
    db.add(m.RefreshToken(user_id=user.id, token_hash=h, family_id=family or uuid.uuid4(),
                          expires_at=datetime.now(UTC) + timedelta(days=s.refresh_token_days)))
    response.set_cookie(REFRESH_COOKIE, raw, httponly=True, secure=s.cookie_secure, samesite="strict",
                        max_age=s.refresh_token_days * 86400, path="/api/v1/auth")
    token, exp = create_access_token(user.id)
    return TokenOut(access_token=token, expires_in=exp, user=_user_out(user))


def _ip(request: Request) -> str:
    return client_ip(request) or "unknown"


@router.post("/register", response_model=TokenOut, status_code=201)
async def register(body: RegisterIn, request: Request, response: Response, db: DB) -> TokenOut:
    await enforce(f"auth:{_ip(request)}", get_settings().auth_rate_limit_per_minute)
    probs = password_problems(body.password)
    if probs:
        raise bad_request("Password must contain " + ", ".join(probs))
    exists = (await db.execute(select(m.User).where(func.lower(m.User.email) == body.email.lower()))).scalar_one_or_none()
    if exists is not None:
        raise APIError(409, "email_taken", "An account with this email already exists")
    user = m.User(email=body.email.lower(), full_name=body.full_name.strip(), password_hash=hash_password(body.password))
    db.add(user)
    await db.flush()
    await audit(db, org_id=None, actor_id=user.id, actor_label=user.email, ip=_ip(request), action="auth.registered",
                resource_type="user", resource_id=user.id)
    out = await _issue(db, response, user)
    await db.commit()
    return out


@router.post("/login", response_model=TokenOut)
async def login(body: LoginIn, request: Request, response: Response, db: DB) -> TokenOut:
    await enforce(f"auth:{_ip(request)}", get_settings().auth_rate_limit_per_minute)
    await enforce(f"login:{body.email.lower()}", 10)
    user = (await db.execute(select(m.User).where(func.lower(m.User.email) == body.email.lower()))).scalar_one_or_none()
    now = datetime.now(UTC)
    generic = APIError(401, "invalid_credentials", "Invalid email or password")
    if user is None:
        dummy_verify()
        await audit(db, org_id=None, actor_id=None, actor_label=body.email.lower(), ip=_ip(request),
                    action="auth.login_failed", resource_type="user", outcome="failure", details={"reason": "unknown"})
        await db.commit()
        raise generic
    if user.locked_until and user.locked_until > now:
        raise APIError(423, "account_locked", "Too many failed attempts. Try again later.")
    if not user.is_active or not verify_password(body.password, user.password_hash):
        user.failed_logins += 1
        if user.failed_logins >= MAX_FAILED:
            user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
            user.failed_logins = 0
        await audit(db, org_id=None, actor_id=user.id, actor_label=user.email, ip=_ip(request),
                    action="auth.login_failed", resource_type="user", resource_id=user.id, outcome="failure")
        await db.commit()
        raise generic
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = now
    await audit(db, org_id=None, actor_id=user.id, actor_label=user.email, ip=_ip(request), action="auth.login",
                resource_type="user", resource_id=user.id)
    out = await _issue(db, response, user)
    await db.commit()
    return out


@router.post("/refresh", response_model=TokenOut)
async def refresh(request: Request, response: Response, db: DB,
                  eip_refresh: str | None = Cookie(default=None)) -> TokenOut:
    await enforce(f"refresh:{_ip(request)}", 60)
    if not eip_refresh:
        raise APIError(401, "unauthenticated", "No session")
    tok = (await db.execute(select(m.RefreshToken).where(m.RefreshToken.token_hash == hash_refresh_token(eip_refresh))
                            .with_for_update())).scalar_one_or_none()
    now = datetime.now(UTC)
    if tok is None or tok.expires_at < now:
        raise APIError(401, "unauthenticated", "Session expired")
    if tok.revoked_at is not None:
        # Reuse of a rotated token => likely theft: revoke the whole family.
        await db.execute(update(m.RefreshToken).where(m.RefreshToken.family_id == tok.family_id,
                                                      m.RefreshToken.revoked_at.is_(None)).values(revoked_at=now))
        await audit(db, org_id=None, actor_id=tok.user_id, ip=_ip(request), action="auth.refresh_reuse_detected",
                    resource_type="user", resource_id=tok.user_id, outcome="denied")
        await db.commit()
        raise APIError(401, "unauthenticated", "Session revoked")
    user = await db.get(m.User, tok.user_id)
    if user is None or not user.is_active:
        raise APIError(401, "unauthenticated", "Account unavailable")
    tok.revoked_at = now
    out = await _issue(db, response, user, family=tok.family_id)
    await db.commit()
    return out


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, db: DB, eip_refresh: str | None = Cookie(default=None)) -> None:
    if eip_refresh:
        tok = (await db.execute(select(m.RefreshToken).where(
            m.RefreshToken.token_hash == hash_refresh_token(eip_refresh)))).scalar_one_or_none()
        if tok is not None:
            await db.execute(update(m.RefreshToken).where(m.RefreshToken.family_id == tok.family_id,
                                                          m.RefreshToken.revoked_at.is_(None))
                             .values(revoked_at=datetime.now(UTC)))
            await audit(db, org_id=None, actor_id=tok.user_id, ip=_ip(request), action="auth.logout",
                        resource_type="user", resource_id=tok.user_id)
            await db.commit()
    response.delete_cookie(REFRESH_COOKIE, path="/api/v1/auth")


@router.get("/me")
async def me(user: CurrentUser, db: DB) -> dict:
    mems = (await db.execute(select(m.Membership).where(m.Membership.user_id == user.id))).scalars().all()
    return {**_user_out(user), "organizations": [
        {"id": str(x.org_id), "name": x.organization.name, "slug": x.organization.slug, "role": x.role,
         "is_demo": x.organization.is_demo} for x in mems]}


@router.post("/change-password", status_code=204)
async def change_password(body: ChangePasswordIn, request: Request, user: CurrentUser, db: DB) -> None:
    if not verify_password(body.current_password, user.password_hash):
        raise APIError(400, "invalid_credentials", "Current password is incorrect")
    probs = password_problems(body.new_password)
    if probs:
        raise bad_request("Password must contain " + ", ".join(probs))
    user.password_hash = hash_password(body.new_password)
    user.password_changed_at = datetime.now(UTC)
    await db.execute(update(m.RefreshToken).where(m.RefreshToken.user_id == user.id, m.RefreshToken.revoked_at.is_(None))
                     .values(revoked_at=datetime.now(UTC)))
    await audit(db, org_id=None, actor_id=user.id, actor_label=user.email, ip=_ip(request),
                action="auth.password_changed", resource_type="user", resource_id=user.id)
    await db.commit()
