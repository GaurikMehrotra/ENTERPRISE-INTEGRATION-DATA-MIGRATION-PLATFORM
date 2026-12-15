"""Creates a clearly-labelled DEMO workspace inside an organization (via the UI or CLI).

Everything created here is marked ``is_demo`` and named with a "[DEMO]" prefix.
"""

from __future__ import annotations

import asyncio
import os
import secrets
from typing import Any

import httpx
from integration_core import MappingSpec
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import models as m
from ..api_errors import conflict
from ..audit import audit
from ..config import get_settings
from .connectors import object_store
from .credentials import create_credential
from .mappings import CUSTOMER_FIELDS, create_version

SAMPLE_DIR = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "sample_data"))
CRM_KEY = os.environ.get("DEMO_CRM_API_KEY", "demo-crm-key")

COUNTRY_MAP = {
    "united states": "US", "usa": "US", "us": "US", "germany": "DE", "deutschland": "DE", "india": "IN",
    "united kingdom": "GB", "uk": "GB", "france": "FR", "canada": "CA", "spain": "ES", "nigeria": "NG",
    "japan": "JP", "czechia": "CZ", "ireland": "IE", "china": "CN", "lebanon": "LB", "sweden": "SE",
    "mexico": "MX", "norway": "NO", "australia": "AU", "romania": "RO", "brazil": "BR", "poland": "PL",
    "vietnam": "VN",
}


def csv_mapping_spec() -> MappingSpec:
    return MappingSpec.model_validate({
        "source_entity": "customers", "target_entity": "customers", "key_field": "external_id",
        "id_source": "customer_id", "updated_at_source": "last_modified",
        "fields": [
            {"target": "external_id", "source": "customer_id", "type": "string", "required": True,
             "transforms": [{"op": "trim"}, {"op": "uppercase"}]},
            {"target": "full_name", "sources": ["first_name", "last_name"], "type": "string", "required": True,
             "transforms": [{"op": "concat", "args": {"separator": " "}}, {"op": "collapse_whitespace"},
                            {"op": "title_case"}]},
            {"target": "email", "source": "Email", "type": "string", "required": True,
             "transforms": [{"op": "trim"}, {"op": "lowercase"}]},
            {"target": "phone", "source": "phone", "type": "string", "transforms": [{"op": "trim"}, {"op": "null_if_empty"}]},
            {"target": "company", "source": "company", "type": "string",
             "transforms": [{"op": "collapse_whitespace"}, {"op": "null_if_empty"}]},
            {"target": "country", "source": "country", "type": "string",
             "transforms": [{"op": "trim"}, {"op": "map_values", "args": {"mapping": COUNTRY_MAP}}, {"op": "uppercase"}]},
            {"target": "lifetime_value", "source": "lifetime_value", "type": "decimal",
             "transforms": [{"op": "to_decimal", "args": {"places": 2}}]},
            {"target": "is_active", "source": "active", "type": "boolean", "transforms": [{"op": "to_boolean"}]},
            {"target": "signup_date", "source": "signup_date", "type": "date", "transforms": [{"op": "to_date"}]},
            {"target": "address.city", "source": "city", "type": "string",
             "transforms": [{"op": "collapse_whitespace"}, {"op": "title_case"}]},
            {"target": "address.postal_code", "source": "postal_code", "type": "string",
             "transforms": [{"op": "trim"}, {"op": "null_if_empty"}]},
        ],
    })


def sql_mapping_spec() -> MappingSpec:
    return MappingSpec.model_validate({
        "source_entity": "customers", "target_entity": "customers", "key_field": "external_id",
        "id_source": "CUST_NO", "updated_at_source": "LAST_UPD_TS",
        "fields": [
            {"target": "external_id", "source": "CUST_NO", "type": "string", "required": True,
             "transforms": [{"op": "trim"}, {"op": "format", "args": {"template": "ERP-{value}"}}]},
            {"target": "full_name", "source": "CUST_NM", "type": "string", "required": True,
             "transforms": [{"op": "collapse_whitespace"}, {"op": "title_case"}]},
            {"target": "email", "source": "CONTACT_EMAIL", "type": "string", "required": True,
             "transforms": [{"op": "trim"}, {"op": "lowercase"}, {"op": "null_if_empty"}]},
            {"target": "phone", "source": "TEL", "type": "string"},
            {"target": "country", "source": "CTRY", "type": "string", "transforms": [{"op": "uppercase"}]},
            {"target": "lifetime_value", "source": "CREDIT_BAL", "type": "decimal",
             "transforms": [{"op": "to_decimal", "args": {"places": 2}}]},
            {"target": "is_active", "source": "ACTIVE_FLG", "type": "boolean", "transforms": [{"op": "to_boolean"}]},
            {"target": "signup_date", "source": "OPEN_DT", "type": "date",
             "transforms": [{"op": "to_date", "args": {"formats": ["%d/%m/%Y"]}}]},
            {"target": "address.city", "source": "CITY", "type": "string", "transforms": [{"op": "title_case"}]},
            {"target": "address.postal_code", "source": "POSTCODE", "type": "string"},
        ],
    })


def rest_mapping_spec() -> MappingSpec:
    return MappingSpec.model_validate({
        "source_entity": "contacts", "target_entity": "customers", "key_field": "external_id",
        "id_source": "contact_id", "updated_at_source": "modified_at",
        "fields": [
            {"target": "external_id", "source": "contact_id", "type": "string", "required": True},
            {"target": "full_name", "sources": ["name.first", "name.last"], "type": "string", "required": True,
             "transforms": [{"op": "concat"}]},
            {"target": "email", "source": "emails[0]", "type": "string", "required": True,
             "transforms": [{"op": "lowercase"}]},
            {"target": "phone", "source": "phone", "type": "string"},
            {"target": "company", "source": "org.name", "type": "string"},
            {"target": "country", "source": "address.country", "type": "string"},
            {"target": "lifetime_value", "source": "balance", "type": "decimal", "transforms": [{"op": "to_decimal"}]},
            {"target": "is_active", "source": "status", "type": "boolean", "transforms": [{"op": "to_boolean"}]},
            {"target": "signup_date", "source": "created", "type": "date", "transforms": [{"op": "to_date"}]},
            {"target": "address.city", "source": "address.city", "type": "string", "transforms": [{"op": "title_case"}]},
            {"target": "address.postal_code", "source": "address.zip", "type": "string"},
        ],
    })


def webhook_mapping_spec() -> MappingSpec:
    return MappingSpec.model_validate({
        "source_entity": "customers", "target_entity": "customers", "key_field": "external_id",
        "id_source": "id", "updated_at_source": "updated_at",
        "fields": [
            {"target": "external_id", "source": "id", "type": "string", "required": True,
             "transforms": [{"op": "format", "args": {"template": "WH-{value}"}}]},
            {"target": "full_name", "source": "name", "type": "string", "required": True,
             "transforms": [{"op": "collapse_whitespace"}]},
            {"target": "email", "source": "email", "type": "string", "required": True,
             "transforms": [{"op": "trim"}, {"op": "lowercase"}]},
            {"target": "country", "source": "country", "type": "string", "transforms": [{"op": "uppercase"}]},
            {"target": "is_active", "source": "active", "type": "boolean", "default": True},
        ],
    })


async def reset_demo_target() -> None:
    s = get_settings()
    async with httpx.AsyncClient(timeout=5, trust_env=False) as c:
        await c.post(f"{s.demo_systems_url}/crm/_admin/reset", headers={"X-API-Key": CRM_KEY})


async def demo_chaos(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read or change the simulated CRM's failure injection (demo control only)."""
    s = get_settings()
    async with httpx.AsyncClient(timeout=5, trust_env=False) as c:
        if settings is None:
            r = await c.get(f"{s.demo_systems_url}/crm/_admin/chaos", headers={"X-API-Key": CRM_KEY})
        else:
            r = await c.post(f"{s.demo_systems_url}/crm/_admin/chaos", headers={"X-API-Key": CRM_KEY}, json=settings)
        r.raise_for_status()
        return r.json()


async def simulate_crm_edit(key: str, changes: dict[str, Any]) -> dict[str, Any]:
    s = get_settings()
    async with httpx.AsyncClient(timeout=5, trust_env=False) as c:
        r = await c.patch(f"{s.demo_systems_url}/crm/customers/{key}", headers={"X-API-Key": CRM_KEY}, json=changes)
        r.raise_for_status()
        return r.json()


async def setup_demo(db: AsyncSession, org: m.Organization, user: m.User, ip: str | None = None) -> dict[str, Any]:
    existing = (await db.execute(select(m.Connector).where(m.Connector.org_id == org.id, m.Connector.is_demo.is_(True))
                                 .limit(1))).scalar_one_or_none()
    if existing is not None:
        raise conflict("A demo workspace already exists in this organization")
    s = get_settings()
    oid = org.id

    # Upload the sample CSV into tenant storage.
    def _upload() -> tuple[str, int, str]:
        with open(os.path.join(SAMPLE_DIR, "customers_messy.csv"), "rb") as f:
            return object_store().put(str(oid), f, suffix=".csv", max_bytes=s.max_upload_mb * 1024 * 1024)

    key, size, sha = await asyncio.to_thread(_upload)
    sf = m.StoredFile(org_id=oid, filename="customers_messy.csv", content_type="text/csv", size_bytes=size, sha256=sha,
                      storage_key=key, purpose="import", created_by=user.id)
    db.add(sf)

    crm_cred = await create_credential(db, oid, user.id, "[DEMO] CRM API key", "api_key",
                                       {"api_key": CRM_KEY, "header_name": "X-API-Key"})
    oauth_cred = await create_credential(db, oid, user.id, "[DEMO] Legacy API OAuth client", "oauth2_client_credentials",
                                         {"token_url": f"{s.demo_systems_url}/legacy-api/oauth/token",
                                          "client_id": "demo-client", "client_secret": "demo-secret"})
    wh_secret = "whsec_" + secrets.token_urlsafe(24)
    wh_cred = await create_credential(db, oid, user.id, "[DEMO] Webhook signing secret", "hmac_secret",
                                      {"secret": wh_secret})

    def conn(name: str, type_: str, role: str, config: dict, cred: m.Credential | None, maxc: int = 1) -> m.Connector:
        c = m.Connector(org_id=oid, name=name, connector_type=type_, role=role, config=config,
                        credential_id=cred.id if cred else None, is_demo=True, created_by=user.id,
                        max_concurrent_jobs=maxc)
        db.add(c)
        return c

    csv_src = conn("[DEMO] Messy customer CSV", "csv_file", "source",
                   {"file_key": key, "file_name": "customers_messy.csv", "entity": "customers", "delimiter": ",",
                    "has_header": True, "encoding": "utf-8-sig", "id_column": "customer_id",
                    "updated_at_column": "last_modified"}, None)
    crm = conn("[DEMO] Simulated CRM", "demo_crm_target", "target",
               {"base_url": f"{s.demo_systems_url}/crm", "entity": "customers"}, crm_cred)
    sql_src = conn("[DEMO] Legacy ERP database", "legacy_sql", "source",
                   {"database": "legacy_erp.sqlite", "tables": [{"entity": "customers", "table": "CUST_MASTER",
                                                                 "id_column": "CUST_NO",
                                                                 "updated_at_column": "LAST_UPD_TS"}]}, None)
    rest_src = conn("[DEMO] Legacy contacts API (OAuth2)", "rest_api_source", "source",
                    {"base_url": f"{s.demo_systems_url}/legacy-api", "page_size": 10,
                     "pagination": {"type": "page_number", "page_param": "page", "size_param": "page_size",
                                    "total_pages_path": "total_pages"},
                     "endpoints": [{"entity": "contacts", "path": "/v1/contacts", "records_path": "items",
                                    "id_field": "contact_id", "updated_at_field": "modified_at",
                                    "incremental_param": "modified_since"}]}, oauth_cred)
    wh_src = conn("[DEMO] Partner webhook", "webhook", "source",
                  {"entity": "customers", "id_field": "id", "updated_at_field": "updated_at"}, wh_cred)
    ed = m.EntityDefinition(org_id=oid, name="customer", version=1, key_field="external_id",
                            description="Canonical customer (demo definition)", fields=CUSTOMER_FIELDS)
    db.add(ed)
    await db.flush()

    mappings = []
    for name, src, spec, policy in [
        ("[DEMO] CSV customers → CRM", csv_src, csv_mapping_spec(), "manual"),
        ("[DEMO] Legacy ERP → CRM", sql_src, sql_mapping_spec(), "source_wins"),
        ("[DEMO] Contacts API → CRM", rest_src, rest_mapping_spec(), "newest_wins"),
        ("[DEMO] Webhook customers → CRM", wh_src, webhook_mapping_spec(), "source_wins"),
    ]:
        mp = m.Mapping(org_id=oid, name=name, source_connector_id=src.id, target_connector_id=crm.id,
                       entity_definition_id=ed.id, source_entity=spec.source_entity, target_entity=spec.target_entity,
                       conflict_policy=policy, description="Demo mapping")
        db.add(mp)
        await db.flush()
        await create_version(db, mp, spec, user.id, "Initial demo mapping", ed)
        mappings.append(mp)
    org.is_demo = True
    await audit(db, org_id=oid, actor_id=user.id, actor_label=user.email, ip=ip, action="demo.workspace_created",
                resource_type="organization", resource_id=oid)
    try:
        await reset_demo_target()
    except httpx.HTTPError:
        pass  # demo systems not running; the CRM connector health check will show it
    return {"connectors": 5, "mappings": [str(mp.id) for mp in mappings], "webhook_secret_hint": wh_secret[-4:]}
