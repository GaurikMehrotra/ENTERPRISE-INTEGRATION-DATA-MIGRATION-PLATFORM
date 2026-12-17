"""FastAPI application: versioned control plane under /api/v1."""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, FastAPI, Header, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from integration_core import set_correlation_id
from integration_core.observability import configure_json_logging
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from .api_errors import APIError, install_error_handlers
from .clientip import client_ip
from .config import get_settings
from .db import engine
from .metrics import HTTP_LATENCY, HTTP_REQUESTS
from .ratelimit import hit
from .routers import auth, connectors, failures, jobs, mappings, ops, orgs, webhooks

settings = get_settings()
configure_json_logging(settings.log_level)



@contextlib.asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """One-service hosting: run the background worker inside the API process when configured."""
    stop = asyncio.Event()
    task = None
    if settings.run_worker_in_api:
        from .worker import run as run_worker

        task = asyncio.create_task(run_worker(stop))
    try:
        yield
    finally:
        stop.set()
        if task is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(task, timeout=70)


app = FastAPI(title="Enterprise Integration & Data Migration Platform", version="0.1.0",
              docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None, lifespan=lifespan)
install_error_handlers(app)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                   allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["*"],
                   expose_headers=["X-Correlation-Id"])

_CID = re.compile(r"^[A-Za-z0-9-]{8,64}$")


@app.middleware("http")
async def correlation_and_metrics(request: Request, call_next):
    cid = request.headers.get("x-correlation-id", "")
    cid = cid if _CID.match(cid) else uuid.uuid4().hex
    set_correlation_id(cid)
    ip = client_ip(request) or "unknown"
    if request.url.path.startswith("/api/v1/"):
        ok, retry = await hit(f"ip:{ip}", settings.api_rate_limit_per_minute * 2)
        if not ok:
            from fastapi.responses import JSONResponse

            return JSONResponse({"error": {"code": "rate_limited", "message": "Too many requests",
                                           "correlation_id": cid}}, status_code=429,
                                headers={"Retry-After": str(retry), "X-Correlation-Id": cid})
    start = time.perf_counter()
    response = await call_next(request)
    route = request.scope.get("route")
    path = getattr(route, "path", "unmatched")
    HTTP_REQUESTS.labels(request.method, path, str(response.status_code)).inc()
    HTTP_LATENCY.labels(request.method, path).observe(time.perf_counter() - start)
    response.headers["X-Correlation-Id"] = cid
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
    return response


api = APIRouter(prefix="/api/v1")
for r in (auth, orgs, connectors, mappings, jobs, failures, ops, webhooks):
    api.include_router(r.router)
app.include_router(api)

if settings.embed_demo_systems:
    # DEMO ONLY: the simulated CRM and legacy API, served by the same process under /demo-systems.
    from demo_systems.app import app as demo_systems_app

    app.mount("/demo-systems", demo_systems_app)


@app.get("/healthz", tags=["system"])
async def healthz() -> dict:
    return {"status": "ok"}


@app.get("/readyz", tags=["system"])
async def readyz() -> dict:
    async with engine().connect() as c:
        await c.execute(text("select 1"))
    return {"status": "ready"}


@app.get("/metrics", include_in_schema=False)
async def metrics(authorization: str | None = Header(default=None)) -> Response:
    tok = settings.metrics_token
    if tok is not None and authorization != f"Bearer {tok.get_secret_value()}":
        raise APIError(401, "unauthenticated", "Metrics token required")
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
