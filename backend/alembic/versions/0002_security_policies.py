"""Row-level security, immutability triggers and application-role grants.

Revision ID: 0002
Revises: 0001
"""
import os

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TENANT_TABLES = [
    "credentials", "connectors", "stored_files", "entity_definitions", "mappings", "mapping_versions", "sync_jobs",
    "job_batches", "record_results", "record_states", "idempotency_records", "source_cursors",
    "quarantine_records", "dead_letters", "conflicts", "reconciliation_reports", "inbound_events",
    "operational_events",
]
APP_ROLE = os.environ.get("EIP_APP_DB_ROLE", "eip_app")
ORG = "NULLIF(current_setting('app.current_org', true), '')::uuid"


def upgrade() -> None:
    # Application role: DML only, no DDL, no ownership => RLS always applies to it.
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")
    op.execute(f"REVOKE UPDATE, DELETE ON audit_events FROM {APP_ROLE}")

    for t in TENANT_TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})")

    # Audit: readable only within the tenant; inserts allowed for the tenant or org-less auth events.
    op.execute("ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_events FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY audit_read ON audit_events FOR SELECT USING (org_id = {ORG})")
    op.execute(f"CREATE POLICY audit_insert ON audit_events FOR INSERT WITH CHECK (org_id IS NULL OR org_id = {ORG})")

    # Append-only audit log.
    op.execute("""
        CREATE FUNCTION audit_events_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'audit_events is append-only'; END $$;
    """)
    op.execute("""CREATE TRIGGER trg_audit_immutable BEFORE UPDATE OR DELETE ON audit_events
                  FOR EACH ROW EXECUTE FUNCTION audit_events_immutable()""")

    # Historical mapping versions can never change.
    op.execute("""
        CREATE FUNCTION mapping_versions_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'mapping versions are immutable; create a new version'; END $$;
    """)
    op.execute("""CREATE TRIGGER trg_mapping_versions_immutable BEFORE UPDATE ON mapping_versions
                  FOR EACH ROW EXECUTE FUNCTION mapping_versions_immutable()""")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_mapping_versions_immutable ON mapping_versions")
    op.execute("DROP FUNCTION IF EXISTS mapping_versions_immutable()")
    op.execute("DROP TRIGGER IF EXISTS trg_audit_immutable ON audit_events")
    op.execute("DROP FUNCTION IF EXISTS audit_events_immutable()")
    op.execute("DROP POLICY IF EXISTS audit_read ON audit_events")
    op.execute("DROP POLICY IF EXISTS audit_insert ON audit_events")
    op.execute("ALTER TABLE audit_events DISABLE ROW LEVEL SECURITY")
    for t in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {t}")
        op.execute(f"ALTER TABLE {t} DISABLE ROW LEVEL SECURITY")
