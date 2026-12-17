-- One-time setup on Neon (or any hosted PostgreSQL): run in the Neon SQL Editor as the owner role.
-- Creates the application role the API uses. It owns nothing and cannot bypass row-level security, so every
-- query it makes is limited to one tenant. Tables, grants and policies are created later by the migrations.
--
-- Replace PASSWORD-HERE with a long random password (letters and digits only, at least 20 characters).
-- If your database is not called neondb, change the last line too.
CREATE ROLE eip_app LOGIN PASSWORD 'PASSWORD-HERE' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
GRANT CONNECT ON DATABASE neondb TO eip_app;
