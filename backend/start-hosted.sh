#!/bin/sh
# Start command for one-service hosting (see Dockerfile and docs/DEPLOYMENT.md).
set -e
# The embedded DEMO systems are reached over the loopback address on this service's own port; this is the only
# address the SSRF policy's development exception allows.
export EIP_DEMO_SYSTEMS_URL="${EIP_DEMO_SYSTEMS_URL:-http://127.0.0.1:${PORT}/demo-systems}"
export EIP_DEV_ALLOWED_HOSTS="${EIP_DEV_ALLOWED_HOSTS:-[\"127.0.0.1:${PORT}\"]}"
python -m alembic upgrade head
exec python -m uvicorn eip.main:app --host 0.0.0.0 --port "${PORT}" --no-server-header
