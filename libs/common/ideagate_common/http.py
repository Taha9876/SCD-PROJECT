"""Client for calls between modules: timeouts, retries, context headers.

``register_app`` wires a module in-process (an ASGI app instead of a URL).
Tests use it to run whole workflows without ports, and it is the only place
where "which address is service X" is decided besides the environment.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx

from . import settings
from .context import outbound_headers
from .metrics import REGISTRY

log = logging.getLogger("ideagate.http")

_APPS: dict[str, Any] = {}
_RETRYABLE = {502, 503, 504}

CALLS = REGISTRY.counter("ideagate_service_calls_total", "Calls to other modules")
CALL_RETRIES = REGISTRY.counter("ideagate_service_call_retries_total", "Retried calls to other modules")


def register_app(name: str, app: Any) -> None:
    _APPS[name] = app


def unregister_all() -> None:
    _APPS.clear()


def is_registered(name: str) -> bool:
    return name in _APPS


def is_configured(name: str) -> bool:
    return name in _APPS or settings.env(f"{name.upper()}_URL") is not None


class ServiceError(Exception):
    def __init__(self, service: str, status: int, detail: Any) -> None:
        super().__init__(f"{service} returned {status}: {detail}")
        self.service = service
        self.status = status
        self.detail = detail


def _detail(resp: httpx.Response) -> Any:
    try:
        body = resp.json()
        return body.get("detail", body) if isinstance(body, dict) else body
    except ValueError:
        return resp.text[:300]


class ServiceClient:
    def __init__(self, name: str, *, timeout: float = 15.0, retries: int = 2, base_url: str | None = None) -> None:
        self.name = name
        self.timeout = timeout
        self.retries = retries
        self._base_url = base_url
        self.last_retries = 0

    def _make(self, timeout: float) -> httpx.AsyncClient:
        app = _APPS.get(self.name)
        if app is not None:
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=f"http://{self.name}", timeout=timeout
            )
        base = self._base_url or settings.service_url(self.name)
        return httpx.AsyncClient(base_url=base, timeout=timeout)

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        retries: int | None = None,
    ) -> Any:
        attempts = (self.retries if retries is None else retries) + 1
        hdrs = {**outbound_headers(), **(headers or {})}
        last_error: Exception | None = None
        self.last_retries = 0
        for attempt in range(attempts):
            if attempt:
                self.last_retries = attempt
                CALL_RETRIES.inc(service=self.name)
                await asyncio.sleep(min(0.2 * 2 ** (attempt - 1), 2.0))
            try:
                async with self._make(timeout or self.timeout) as client:
                    resp = await client.request(method, path, json=json, params=params, headers=hdrs)
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                last_error = exc
                CALLS.inc(service=self.name, outcome="transport_error")
                continue
            if resp.status_code in _RETRYABLE and attempt < attempts - 1:
                CALLS.inc(service=self.name, outcome=str(resp.status_code))
                last_error = ServiceError(self.name, resp.status_code, _detail(resp))
                continue
            CALLS.inc(service=self.name, outcome=str(resp.status_code))
            if resp.status_code >= 400:
                raise ServiceError(self.name, resp.status_code, _detail(resp))
            if not resp.content:
                return None
            return resp.json()
        if isinstance(last_error, ServiceError):
            raise last_error
        raise ServiceError(self.name, 503, f"unreachable: {type(last_error).__name__}: {last_error}")

    async def get(self, path: str, **kw: Any) -> Any:
        return await self.request("GET", path, **kw)

    async def post(self, path: str, json: Any = None, **kw: Any) -> Any:
        return await self.request("POST", path, json=json, **kw)

    async def put(self, path: str, json: Any = None, **kw: Any) -> Any:
        return await self.request("PUT", path, json=json, **kw)

    async def stream_lines(self, path: str, *, params: dict[str, Any] | None = None,
                           headers: dict[str, str] | None = None) -> AsyncIterator[str]:
        """Yield lines of a streaming response (used to relay server-sent events)."""
        hdrs = {**outbound_headers(), **(headers or {})}
        async with (
            self._make(timeout=None) as client,  # type: ignore[arg-type]
            client.stream("GET", path, params=params, headers=hdrs) as resp,
        ):
            if resp.status_code >= 400:
                raise ServiceError(self.name, resp.status_code, await resp.aread())
            async for line in resp.aiter_lines():
                yield line
