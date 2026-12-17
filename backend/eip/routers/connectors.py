"""Connectors, credentials, file uploads, connection tests, schema discovery, target inspection."""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC
from typing import Any

from fastapi import APIRouter, File, Query, UploadFile
from integration_core.connectors import Capability
from integration_core.connectors.builtin import sniff_csv
from integration_core.errors import SecurityViolation
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from .. import models as m
from ..api_errors import APIError, bad_request, conflict
from ..audit import audit
from ..config import get_settings
from ..deps import Perm, get_scoped
from ..services import connectors as csvc
from ..services.credentials import create_credential, rotate_credential
from .common import Pg, page_out, paginate, safe_payload, ser

router = APIRouter(tags=["connectors"])

CONN_FIELDS = ["id", "name", "connector_type", "role", "config", "credential_id", "is_active", "is_demo",
               "max_concurrent_jobs", "health_status", "health_message", "health_latency_ms", "last_health_at",
               "created_at", "updated_at"]
CRED_FIELDS = ["id", "name", "kind", "fingerprint", "public_metadata", "key_id", "rotated_at", "created_at"]


def conn_out(c: m.Connector) -> dict[str, Any]:
    spec = csvc.registry.get(c.connector_type).spec
    return ser(c, CONN_FIELDS, display_type=spec.display_name, capabilities=sorted(x.value for x in spec.capabilities),
               credential_name=c.credential.name if c.credential else None)


@router.get("/connector-types")
async def connector_types() -> list[dict[str, Any]]:
    return [s.describe() for s in csvc.registry.specs()]


class ConnectorIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    connector_type: str
    config: dict[str, Any]
    credential_id: uuid.UUID | None = None
    max_concurrent_jobs: int = Field(default=1, ge=1, le=10)


class ConnectorPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    config: dict[str, Any] | None = None
    credential_id: uuid.UUID | None = None
    clear_credential: bool = False
    is_active: bool | None = None
    max_concurrent_jobs: int | None = Field(default=None, ge=1, le=10)


async def _check_credential(ctx: Any, cred_id: uuid.UUID | None, connector_type: str) -> None:
    if cred_id is None:
        return
    cred = await get_scoped(ctx, m.Credential, cred_id, "Credential")
    spec = csvc.registry.get(connector_type).spec
    if cred.kind not in {a.value for a in spec.auth_types}:
        raise bad_request(f"{spec.display_name} does not support '{cred.kind}' credentials")


def _validated_config(connector_type: str, config: dict[str, Any]) -> dict[str, Any]:
    cfg = csvc.registry.validate_config(connector_type, config)
    try:
        csvc.validate_connector_urls(cfg)
    except SecurityViolation as exc:
        raise bad_request(f"URL rejected by security policy: {exc.safe_message}") from None
    return cfg


@router.get("/connectors")
async def list_connectors(ctx: Perm("connectors.read"), p: Pg,
                          role: str | None = Query(None, pattern="^(source|target)$"), q: str | None = None) -> dict:
    stmt = select(m.Connector).where(m.Connector.org_id == ctx.org_id).order_by(m.Connector.created_at.desc())
    if role:
        stmt = stmt.where(m.Connector.role == role)
    if q:
        stmt = stmt.where(m.Connector.name.ilike(f"%{q[:50]}%"))
    rows, total = await paginate(ctx.db, stmt, p)
    return page_out([conn_out(c) for c in rows], total, p)


@router.post("/connectors", status_code=201)
async def create_connector(body: ConnectorIn, ctx: Perm("connectors.write")) -> dict[str, Any]:
    cfg = _validated_config(body.connector_type, body.config)
    await _check_credential(ctx, body.credential_id, body.connector_type)
    if body.connector_type == "csv_file":
        await _check_file(ctx, cfg["file_key"])
    spec = csvc.registry.get(body.connector_type).spec
    c = m.Connector(org_id=ctx.org_id, name=body.name, connector_type=body.connector_type,
                    role=csvc.connector_role(body.connector_type), config=cfg, credential_id=body.credential_id,
                    max_concurrent_jobs=body.max_concurrent_jobs, created_by=ctx.user.id, is_demo=spec.is_demo)
    ctx.db.add(c)
    try:
        await ctx.db.flush()
    except Exception:  # noqa: BLE001
        raise conflict("A connector with this name already exists") from None
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="connector.created", resource_type="connector", resource_id=c.id,
                details={"type": c.connector_type, "name": c.name})
    await ctx.db.commit()
    await ctx.db.refresh(c)
    return conn_out(c)


async def _check_file(ctx: Any, key: str) -> None:
    f = (await ctx.db.execute(select(m.StoredFile).where(m.StoredFile.org_id == ctx.org_id,
                                                         m.StoredFile.storage_key == key))).scalar_one_or_none()
    if f is None:
        raise bad_request("Uploaded file not found")


@router.get("/connectors/{connector_id}")
async def get_connector(connector_id: uuid.UUID, ctx: Perm("connectors.read")) -> dict[str, Any]:
    c = await get_scoped(ctx, m.Connector, connector_id, "Connector")
    usage = (await ctx.db.execute(select(func.count()).select_from(m.Mapping).where(
        (m.Mapping.source_connector_id == c.id) | (m.Mapping.target_connector_id == c.id)))).scalar_one()
    last_ok = (await ctx.db.execute(select(func.max(m.SyncJob.finished_at)).join(m.Mapping, m.Mapping.id == m.SyncJob.mapping_id)
                                    .where((m.Mapping.source_connector_id == c.id) | (m.Mapping.target_connector_id == c.id),
                                           m.SyncJob.status == "completed"))).scalar_one()
    last_fail = (await ctx.db.execute(select(func.max(m.SyncJob.finished_at)).join(m.Mapping, m.Mapping.id == m.SyncJob.mapping_id)
                                      .where((m.Mapping.source_connector_id == c.id) | (m.Mapping.target_connector_id == c.id),
                                             m.SyncJob.status.in_(["failed", "partially_completed"])))).scalar_one()
    return {**conn_out(c), "mapping_count": usage,
            "last_successful_sync": last_ok.isoformat() if last_ok else None,
            "last_failed_sync": last_fail.isoformat() if last_fail else None,
            "config_schema": csvc.registry.get(c.connector_type).spec.config_model.model_json_schema()}


@router.patch("/connectors/{connector_id}")
async def update_connector(connector_id: uuid.UUID, body: ConnectorPatch, ctx: Perm("connectors.write")) -> dict:
    c = await get_scoped(ctx, m.Connector, connector_id, "Connector")
    changed: dict[str, Any] = {}
    if body.config is not None:
        c.config = _validated_config(c.connector_type, body.config)
        changed["config"] = True
    if body.clear_credential:
        c.credential_id = None
        changed["credential"] = None
    elif body.credential_id is not None:
        await _check_credential(ctx, body.credential_id, c.connector_type)
        c.credential_id = body.credential_id
        changed["credential"] = str(body.credential_id)
    for f in ("name", "is_active", "max_concurrent_jobs"):
        v = getattr(body, f)
        if v is not None:
            setattr(c, f, v)
            changed[f] = v
    from datetime import datetime

    c.updated_at = datetime.now(UTC)
    c.health_status = "unknown" if "config" in changed or "credential" in changed else c.health_status
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="connector.updated", resource_type="connector", resource_id=c.id, details=changed)
    await ctx.db.commit()
    await ctx.db.refresh(c)
    return conn_out(c)


@router.post("/connectors/{connector_id}/test")
async def test_connector(connector_id: uuid.UUID, ctx: Perm("connectors.test")) -> dict[str, Any]:
    c = await get_scoped(ctx, m.Connector, connector_id, "Connector")
    report = await csvc.run_health_check(ctx.db, c, actor_id=str(ctx.user.id))
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="connector.tested", resource_type="connector", resource_id=c.id,
                details={"status": report.status.value})
    await ctx.db.commit()
    return report.model_dump(mode="json")


@router.get("/connectors/{connector_id}/entities")
async def discover_entities(connector_id: uuid.UUID, ctx: Perm("connectors.read")) -> list[dict[str, Any]]:
    c = await get_scoped(ctx, m.Connector, connector_id, "Connector")
    if c.role != "source":
        raise bad_request("Entity discovery is available for source connectors")
    async with csvc.open_connector(c, actor_id=str(ctx.user.id)) as conn:
        ents = await conn.list_entities()
    return [{**e.model_dump(mode="json"),
             "fields": [{**f.model_dump(mode="json"), "sample": safe_payload(f.sample)} for f in e.fields]} for e in ents]


@router.get("/connectors/{connector_id}/sample")
async def sample(connector_id: uuid.UUID, ctx: Perm("connectors.read"), entity: str = Query(..., max_length=60),
                 limit: int = Query(10, ge=1, le=50)) -> list[dict[str, Any]]:
    c = await get_scoped(ctx, m.Connector, connector_id, "Connector")
    async with csvc.open_connector(c, actor_id=str(ctx.user.id)) as conn:
        recs = await conn.sample(entity, limit)
    return [{**r.model_dump(mode="json"), "data": safe_payload(r.data)} for r in recs]


@router.get("/connectors/{connector_id}/target-records")
async def target_records(connector_id: uuid.UUID, ctx: Perm("records.read"), entity: str = Query(..., max_length=60),
                         limit: int = Query(200, ge=1, le=1000)) -> list[dict[str, Any]]:
    """Inspect records currently stored in a target system (e.g. the demo CRM)."""
    c = await get_scoped(ctx, m.Connector, connector_id, "Connector")
    async with csvc.open_connector(c, actor_id=str(ctx.user.id)) as conn:
        if Capability.LIST not in conn.capabilities():
            raise bad_request("This target does not support listing records")
        recs = await conn.list_records(entity, limit)
    return [{"key": r.key, "updated_at": r.updated_at.isoformat() if r.updated_at else None,
             "data": safe_payload(r.data)} for r in recs]


# ------------------------------------------------------------------ files
ALLOWED_UPLOAD = {".csv": "text/csv", ".txt": "text/plain", ".tsv": "text/tab-separated-values"}


@router.post("/files", status_code=201)
async def upload_file(ctx: Perm("files.upload"), file: UploadFile = File(...)) -> dict[str, Any]:  # noqa: B008
    s = get_settings()
    name = os.path.basename(file.filename or "upload.csv")[:255]
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_UPLOAD:
        raise bad_request("Only .csv, .tsv and .txt files are accepted")
    head = await file.read(65536)
    if b"\x00" in head and not head.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise bad_request("File appears to be binary, not delimited text")
    await file.seek(0)
    try:
        key, size, sha = await asyncio.to_thread(csvc.object_store().put, str(ctx.org_id), file.file, suffix=".csv",
                                                 max_bytes=s.max_upload_mb * 1024 * 1024)
    except SecurityViolation as exc:
        raise APIError(413, "file_too_large", exc.safe_message) from None
    sf = m.StoredFile(org_id=ctx.org_id, filename=name, content_type=ALLOWED_UPLOAD[ext], size_bytes=size, sha256=sha,
                      storage_key=key, created_by=ctx.user.id)
    ctx.db.add(sf)
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="file.uploaded", resource_type="file", resource_id=sf.id, details={"name": name, "size": size})
    await ctx.db.commit()
    try:
        sniff = sniff_csv(head)
    except Exception:  # noqa: BLE001
        sniff = {}
    return {**ser(sf, ["id", "filename", "size_bytes", "sha256", "storage_key", "created_at"]), "sniff": sniff}


@router.get("/files")
async def list_files(ctx: Perm("connectors.read"), p: Pg) -> dict:
    rows, total = await paginate(ctx.db, select(m.StoredFile).where(m.StoredFile.org_id == ctx.org_id)
                                 .order_by(m.StoredFile.created_at.desc()), p)
    return page_out([ser(f, ["id", "filename", "size_bytes", "sha256", "storage_key", "created_at"]) for f in rows],
                    total, p)


# ------------------------------------------------------------------ credentials
class CredentialIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    kind: str = Field(pattern="^(api_key|oauth2_client_credentials|oauth2_refresh_token|basic|hmac_secret)$")
    secret: dict[str, Any]


class RotateIn(BaseModel):
    secret: dict[str, Any]


@router.get("/credentials")
async def list_credentials(ctx: Perm("credentials.read")) -> list[dict[str, Any]]:
    rows = (await ctx.db.execute(select(m.Credential).where(m.Credential.org_id == ctx.org_id)
                                 .order_by(m.Credential.created_at.desc()))).scalars().all()
    return [ser(c, CRED_FIELDS) for c in rows]


@router.post("/credentials", status_code=201)
async def add_credential(body: CredentialIn, ctx: Perm("credentials.write")) -> dict[str, Any]:
    if body.kind in ("oauth2_client_credentials", "oauth2_refresh_token") and body.secret.get("token_url"):
        try:
            from integration_core.security import validate_url

            validate_url(body.secret["token_url"], csvc.url_policy())
        except SecurityViolation as exc:
            raise bad_request(f"Token URL rejected: {exc.safe_message}") from None
    cred = await create_credential(ctx.db, ctx.org_id, ctx.user.id, body.name, body.kind, body.secret)
    try:
        await ctx.db.flush()
    except Exception:  # noqa: BLE001
        raise conflict("A credential with this name already exists") from None
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="credential.created", resource_type="credential", resource_id=cred.id,
                details={"kind": body.kind, "name": body.name})
    await ctx.db.commit()
    return ser(cred, CRED_FIELDS)


@router.post("/credentials/{cred_id}/rotate")
async def rotate(cred_id: uuid.UUID, body: RotateIn, ctx: Perm("credentials.write")) -> dict[str, Any]:
    cred = await get_scoped(ctx, m.Credential, cred_id, "Credential")
    await rotate_credential(ctx.db, cred, body.secret)
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="credential.rotated", resource_type="credential", resource_id=cred.id)
    await ctx.db.commit()
    return ser(cred, CRED_FIELDS)


@router.delete("/credentials/{cred_id}", status_code=204)
async def delete_credential(cred_id: uuid.UUID, ctx: Perm("credentials.write")) -> None:
    cred = await get_scoped(ctx, m.Credential, cred_id, "Credential")
    used = (await ctx.db.execute(select(func.count()).select_from(m.Connector).where(
        m.Connector.credential_id == cred.id))).scalar_one()
    if used:
        raise conflict(f"Credential is used by {used} connector(s)")
    await ctx.db.delete(cred)
    await audit(ctx.db, org_id=ctx.org_id, actor_id=ctx.user.id, actor_label=ctx.user.email, ip=ctx.ip,
                action="credential.deleted", resource_type="credential", resource_id=cred.id)
    await ctx.db.commit()
