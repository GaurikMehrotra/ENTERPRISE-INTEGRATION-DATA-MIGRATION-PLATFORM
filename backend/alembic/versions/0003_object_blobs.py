"""Uploaded file contents in PostgreSQL (``EIP_STORAGE_BACKEND=database``), under row-level security.

Revision ID: 0003
Revises: 0002
"""
import os

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

APP_ROLE = os.environ.get("EIP_APP_DB_ROLE", "eip_app")
ORG = "NULLIF(current_setting('app.current_org', true), '')::uuid"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE object_blobs (
            key text PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            size_bytes bigint NOT NULL,
            sha256 text NOT NULL,
            data bytea NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX ix_object_blobs_org ON object_blobs (org_id)")
    op.execute(f"GRANT SELECT, INSERT, DELETE ON object_blobs TO {APP_ROLE}")
    op.execute("ALTER TABLE object_blobs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE object_blobs FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON object_blobs USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS object_blobs")
