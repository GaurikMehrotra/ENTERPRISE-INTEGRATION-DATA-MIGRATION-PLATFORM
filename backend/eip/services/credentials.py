"""Credential management: encrypted at rest, bound to (tenant, credential id), never returned."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from integration_core.security import (
    CredentialRef, CredentialSecret, credential_fingerprint, dump_credential_secret, parse_credential,
)

from .. import models as m
from ..api_errors import bad_request
from ..db import org_session
from ..security import encryption_provider

PUBLIC_FIELDS = {"header_name", "placement", "query_param", "prefix", "token_url", "client_id", "scope", "audience",
                 "auth_method", "username"}


def _ad(org_id: uuid.UUID, cred_id: uuid.UUID) -> bytes:
    return f"{org_id}:{cred_id}".encode()


def validate_secret(kind: str, data: dict[str, Any]) -> CredentialSecret:
    try:
        return parse_credential({**data, "kind": kind})
    except ValidationError as exc:
        msgs = [f"{'.'.join(map(str, e['loc'][1:]))}: {e['msg']}" for e in exc.errors(include_url=False)[:5]]
        raise bad_request("Invalid credential", msgs) from None


def _encrypt(org_id: uuid.UUID, cred_id: uuid.UUID, secret: BaseModel) -> tuple[bytes, str]:
    p = encryption_provider()
    return p.encrypt(json.dumps(dump_credential_secret(secret)).encode(), associated_data=_ad(org_id, cred_id)), p.key_id


def public_metadata(secret: BaseModel) -> dict[str, Any]:
    return {k: v for k, v in secret.model_dump(mode="json").items() if k in PUBLIC_FIELDS}


async def create_credential(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID | None, name: str, kind: str,
                            data: dict[str, Any]) -> m.Credential:
    secret = validate_secret(kind, data)
    cid = uuid.uuid4()
    ct, key_id = _encrypt(org_id, cid, secret)
    cred = m.Credential(id=cid, org_id=org_id, name=name, kind=kind, ciphertext=ct, key_id=key_id,
                        fingerprint=credential_fingerprint(secret), public_metadata=public_metadata(secret),
                        created_by=user_id)
    db.add(cred)
    return cred


async def rotate_credential(db: AsyncSession, cred: m.Credential, data: dict[str, Any]) -> None:
    secret = validate_secret(cred.kind, data)
    cred.ciphertext, cred.key_id = _encrypt(cred.org_id, cred.id, secret)
    cred.fingerprint = credential_fingerprint(secret)
    cred.public_metadata = public_metadata(secret)
    cred.rotated_at = datetime.now(timezone.utc)


def decrypt_credential(cred: m.Credential) -> CredentialSecret:
    raw = encryption_provider().decrypt(cred.ciphertext, associated_data=_ad(cred.org_id, cred.id))
    return parse_credential(json.loads(raw))


async def persist_rotated_secret(ref: CredentialRef | None, new_secret: BaseModel) -> None:
    """Rotation callback used by OAuth2 refresh-token providers (separate transaction)."""
    if ref is None:
        return
    async with org_session(ref.tenant_id) as db:
        cred = await db.get(m.Credential, uuid.UUID(ref.credential_id))
        if cred is not None:
            cred.ciphertext, cred.key_id = _encrypt(cred.org_id, cred.id, new_secret)
            cred.fingerprint = credential_fingerprint(new_secret)
            cred.rotated_at = datetime.now(timezone.utc)
            await db.commit()


class DbCredentialResolver:
    """integration_core.security.CredentialResolver backed by the credentials table."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def resolve(self, ref: CredentialRef) -> CredentialSecret:
        cred = await self.db.get(m.Credential, uuid.UUID(ref.credential_id))
        if cred is None or str(cred.org_id) != ref.tenant_id:
            raise bad_request("Credential not found")
        return decrypt_credential(cred)
