"""Fetch with allow-list, robots.txt, rate limit, cache, retries and sanitiser."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

import httpx

from ideagate_common import settings
from ideagate_common.metrics import REGISTRY
from ideagate_common.schemas import FetchRequest, FetchResponse

from .policy import PolicyError, RateLimiter, RobotsCache, load_policy, rule_for
from .sanitizer import sanitize_json, sanitize_text

log = logging.getLogger("toollayer.fetch")

FETCHES = REGISTRY.counter("ideagate_fetch_total", "Fetches by domain and outcome")
BLOCKED_INJECTIONS = REGISTRY.counter("ideagate_blocked_injections_total", "Instruction-like segments removed")
PAGES = REGISTRY.counter("ideagate_pages_total", "Pages fetched per run")


class Fetcher:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.limiter = RateLimiter()
        self.robots = RobotsCache()
        self.transport = transport
        self.cache_dir = Path(settings.env("FETCH_CACHE_DIR", "/tmp/ideagate-fetch-cache") or "")
        self.pages_by_run: dict[str, int] = {}

    def _client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self.transport, timeout=timeout, follow_redirects=False)

    def _cache_path(self, req: FetchRequest) -> Path:
        digest = hashlib.sha256(f"{req.format}|{req.url}".encode()).hexdigest()[:32]
        return self.cache_dir / f"{digest}.json"

    def _cache_get(self, req: FetchRequest, ttl: int) -> dict[str, Any] | None:
        path = self._cache_path(req)
        if path.exists() and time.time() - path.stat().st_mtime < ttl:
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                return None
        return None

    def _cache_put(self, req: FetchRequest, payload: dict[str, Any]) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = self._cache_path(req).with_suffix(".tmp")
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(tmp, self._cache_path(req))
        except OSError as exc:  # a full disk must not fail the fetch
            log.warning("fetch cache write failed: %s", exc)

    async def _ensure_robots(self, host: str, user_agent: str, timeout: float) -> None:
        if self.robots.known(host):
            return
        try:
            async with self._client(timeout) as client:
                resp = await client.get(f"https://{host}/robots.txt", headers={"User-Agent": user_agent})
            self.robots.store(host, resp.status_code, resp.text if resp.status_code < 300 else "")
        except httpx.HTTPError:
            self.robots.store(host, 503, "")

    async def fetch(self, req: FetchRequest, run_id: str | None = None) -> FetchResponse:
        policy = load_policy()
        rule = rule_for(req.url, policy)  # raises PolicyError(403)
        user_agent = policy.get("user_agent", "IdeaGate/1.0")
        timeout = float(policy.get("timeout_seconds", 30))
        ttl = int(policy.get("cache_ttl_seconds", 21600))

        cached = self._cache_get(req, ttl)
        if cached is not None:
            FETCHES.inc(domain=rule.host, outcome="cache")
            return FetchResponse(**cached, from_cache=True)

        await self._ensure_robots(rule.host, user_agent, timeout)
        if not self.robots.allowed(req.url, user_agent):
            FETCHES.inc(domain=rule.host, outcome="robots_denied")
            raise PolicyError(451, f"robots.txt of {rule.host} does not allow this URL")

        headers = {"User-Agent": user_agent, "Accept": "application/json" if req.format == "json" else "text/html,*/*"}
        if rule.token_env and (token := settings.env(rule.token_env)):
            headers["Authorization"] = f"Bearer {token}"

        retries = int(policy.get("max_retries", 2))
        resp: httpx.Response | None = None
        for attempt in range(retries + 1):
            await self.limiter.acquire(rule.host, rule.rate_per_minute)
            try:
                async with self._client(timeout) as client:
                    resp = await client.get(req.url, headers=headers)
            except httpx.HTTPError as exc:
                FETCHES.inc(domain=rule.host, outcome="network_error")
                if attempt == retries:
                    raise PolicyError(504, f"fetch failed: {type(exc).__name__}") from exc
                await asyncio.sleep(1.5 * 2**attempt)
                continue
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                retry_after = float(resp.headers.get("retry-after", 2 * 2**attempt))
                await asyncio.sleep(min(retry_after, 20))
                continue
            break
        assert resp is not None
        if len(resp.content) > req.max_bytes:
            raise PolicyError(413, f"response larger than {req.max_bytes} bytes")
        if run_id:
            self.pages_by_run[run_id] = self.pages_by_run.get(run_id, 0) + 1
        PAGES.inc(purpose=req.purpose)
        FETCHES.inc(domain=rule.host, outcome=str(resp.status_code))

        removed = 0
        content: Any
        if resp.status_code >= 400:
            content = None
        elif req.format == "json":
            try:
                content, removed = sanitize_json(resp.json())
            except ValueError as exc:
                raise PolicyError(502, "upstream did not return JSON") from exc
        else:
            content, removed = sanitize_text(resp.text)
        if removed:
            BLOCKED_INJECTIONS.inc(removed, domain=rule.host)
        out = FetchResponse(url=req.url, status=resp.status_code, content=content, sanitized_segments=removed)
        if resp.status_code < 400:
            self._cache_put(req, out.model_dump(mode="json", exclude={"from_cache"}))
        return out
