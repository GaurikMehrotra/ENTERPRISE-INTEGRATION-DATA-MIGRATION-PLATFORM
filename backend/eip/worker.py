"""Background worker: claims tasks from the PostgreSQL queue and executes them.

Run: ``python -m eip.worker``. Run several processes for more throughput; leases and
``SKIP LOCKED`` make that safe. Prometheus metrics are served on ``EIP_WORKER_METRICS_PORT``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import uuid

from prometheus_client import start_http_server

from integration_core import TenantContext, tenant_scope
from integration_core.observability import configure_json_logging

from .config import get_settings
from .db import org_session
from .services import queue
from .services.runner import TaskResult, run_job
from .services.webhooks import process_pending

log = logging.getLogger("eip.worker")
HANDLERS = {"run_job": run_job, "process_webhooks": process_pending}


async def handle(task: dict) -> None:
    ctx = TenantContext(tenant_id=str(task["org_id"]), actor_type="system", actor_id="worker")
    with tenant_scope(ctx):
        log.info("task started", extra={"fields": {"task_id": task["id"], "kind": task["kind"]}})
        handler = HANDLERS.get(task["kind"])
        result: TaskResult | None = None
        error: str | None = None
        try:
            if handler is None:
                error = f"unknown task kind {task['kind']}"
            else:
                result = await handler(task)
        except Exception as exc:  # noqa: BLE001
            log.exception("task failed", extra={"fields": {"task_id": task["id"]}})
            error = type(exc).__name__
        async with org_session(None) as db:
            if isinstance(result, TaskResult) and result.retry_in is not None:
                await queue.finish(db, task["id"], error=result.error, retry_in=result.retry_in)
            elif error and task["attempts"] < 5:
                await queue.finish(db, task["id"], error=error, retry_in=10 * task["attempts"])
            else:
                await queue.finish(db, task["id"], error=error)
        log.info("task finished", extra={"fields": {"task_id": task["id"], "error": error}})


async def main() -> None:
    s = get_settings()
    configure_json_logging(s.log_level)
    port = int(os.environ.get("EIP_WORKER_METRICS_PORT", "9101"))
    try:
        start_http_server(port, addr="127.0.0.1")
    except OSError:
        log.warning("worker metrics port in use; metrics disabled")
    worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    sem = asyncio.Semaphore(s.worker_concurrency)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:   # Windows event loops do not support signal handlers
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    running: set[asyncio.Task] = set()
    log.info("worker started", extra={"fields": {"worker": worker_id, "concurrency": s.worker_concurrency}})
    while not stop.is_set():
        await sem.acquire()
        try:
            async with org_session(None) as db:
                task = await queue.claim(db, worker_id, s.task_lease_seconds)
        except Exception:  # noqa: BLE001
            log.exception("claim failed")
            task = None
        if task is None:
            sem.release()
            try:
                await asyncio.wait_for(stop.wait(), timeout=s.worker_poll_seconds)
            except asyncio.TimeoutError:
                pass
            continue
        t = asyncio.create_task(handle(task))
        running.add(t)
        t.add_done_callback(lambda tt: (running.discard(tt), sem.release()))
    log.info("worker stopping; waiting for running tasks")
    if running:
        await asyncio.wait(running, timeout=60)


if __name__ == "__main__":
    asyncio.run(main())
