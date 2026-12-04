"""FastAPI scaffolding shared by every module.

Each service gets the same ``/health`` (process alive), ``/ready`` (can serve
now), ``/metrics`` (Prometheus text, or JSON with ``?format=json``), request
ids, run-context propagation and JSON logs.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from .context import parent_step_var, request_id_var, run_id_var, user_id_var
from .metrics import REGISTRY

ReadyCheck = Callable[[], bool | Awaitable[bool]]

HTTP_REQUESTS = REGISTRY.counter("http_requests_total", "HTTP requests by route and status")
HTTP_LATENCY = REGISTRY.histogram("http_request_duration_seconds", "HTTP request latency by route")


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)),
            "level": record.levelname,
            "service": self.service,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if run_id := run_id_var.get():
            payload["run_id"] = run_id
        if trace := getattr(record, "trace", None):
            payload["trace"] = trace
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(service: str) -> None:
    root = logging.getLogger()
    if getattr(root, "_ideagate_configured", False):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service))
    root.handlers = [handler]
    root.setLevel(os.environ.get("LOG_LEVEL", "INFO").strip().upper() or "INFO")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    root._ideagate_configured = True  # type: ignore[attr-defined]


def create_app(
    service: str,
    *,
    version: str = "1.0.0",
    title: str | None = None,
    ready_check: ReadyCheck | None = None,
    lifespan: Any = None,
) -> FastAPI:
    os.environ.setdefault("SERVICE_NAME", service)
    configure_logging(service)
    app = FastAPI(title=title or f"IdeaGate {service}", version=version, lifespan=lifespan)
    app.state.service = service
    log = logging.getLogger(service)

    @app.middleware("http")
    async def context_middleware(request: Request, call_next: Callable[[Request], Awaitable[Any]]) -> Any:
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        tokens = [
            (request_id_var, request_id_var.set(rid)),
            (run_id_var, run_id_var.set(request.headers.get("x-run-id"))),
            (parent_step_var, parent_step_var.set(request.headers.get("x-parent-step"))),
            (user_id_var, user_id_var.set(request.headers.get("x-user-id"))),
        ]
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            log.exception("unhandled error on %s %s", request.method, request.url.path)
            response = JSONResponse({"detail": "internal error", "request_id": rid}, status_code=500)
        finally:
            for var, token in reversed(tokens):
                var.reset(token)
        route = request.scope.get("route")
        path = getattr(route, "path", "unmatched")
        HTTP_REQUESTS.inc(service=service, method=request.method, route=path, status=str(status))
        HTTP_LATENCY.observe(time.perf_counter() - started, service=service, route=path)
        response.headers["X-Request-Id"] = rid
        return response

    @app.get("/health", tags=["ops"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": service, "version": version}

    @app.get("/ready", tags=["ops"])
    async def ready() -> Any:
        ok = True
        detail = "ready"
        if ready_check is not None:
            try:
                result = ready_check()
                ok = bool(await result) if inspect.isawaitable(result) else bool(result)
            except Exception as exc:  # noqa: BLE001
                ok, detail = False, f"{type(exc).__name__}: {exc}"
        if not ok:
            return JSONResponse({"status": "not-ready", "service": service, "detail": detail}, status_code=503)
        return {"status": "ready", "service": service}

    @app.get("/metrics", tags=["ops"])
    async def metrics(format: str = "prometheus") -> Any:
        if format == "json":
            return REGISTRY.snapshot()
        return PlainTextResponse(REGISTRY.render(), media_type="text/plain; version=0.0.4")

    return app
