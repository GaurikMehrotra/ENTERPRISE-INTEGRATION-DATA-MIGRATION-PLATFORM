-- Application runtime role: DML only, owns nothing, so row-level security always applies.
-- Table privileges and RLS policies are granted by Alembic migration 0002_security_policies.
CREATE ROLE eip_app LOGIN PASSWORD 'eip_app_dev' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
GRANT CONNECT ON DATABASE eip TO eip_app;
