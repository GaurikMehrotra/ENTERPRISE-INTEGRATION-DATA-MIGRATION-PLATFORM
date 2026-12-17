# Backend for one-service hosting (for example Render's free web service): API + background worker + the DEMO
# systems in one process, files in PostgreSQL. Build from the repository root:  docker build -t eip-backend .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

COPY packages/integration_core packages/integration_core
COPY backend backend
COPY sample_data sample_data
RUN pip install ./packages/integration_core && pip install -e ./backend \
    && useradd --create-home --uid 10001 app && mkdir -p /app/backend/var && chown -R app /app/backend/var

USER app
WORKDIR /app/backend
ENV EIP_ENVIRONMENT=demo \
    EIP_RUN_WORKER_IN_API=true \
    EIP_EMBED_DEMO_SYSTEMS=true \
    EIP_STORAGE_BACKEND=database \
    EIP_WORKER_IDLE_MAX_SECONDS=600 \
    EIP_WORKER_CONCURRENCY=2 \
    EIP_DB_POOL_SIZE=5 \
    EIP_MAX_UPLOAD_MB=4 \
    EIP_COOKIE_SECURE=true \
    EIP_SQLITE_SOURCE_ROOT=/app/sample_data \
    PORT=10000
EXPOSE 10000
CMD ["sh", "start-hosted.sh"]
