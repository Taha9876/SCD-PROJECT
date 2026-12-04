"""Cache for verdicts and retrieval results (Redis, or memory in development).

Keys always carry the versions that make an answer valid: profile version,
rubric set, engine config and index version. A rule change therefore misses
the cache instead of serving an old answer (guide Section 12).
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any

from . import settings
from .metrics import REGISTRY

log = logging.getLogger("ideagate.cache")
CACHE_REQUESTS = REGISTRY.counter("ideagate_cache_requests_total", "Cache lookups by namespace and result")


def make_key(kind: str, versions: dict[str, Any], payload: Any) -> str:
    version_part = ":".join(f"{k}={versions[k]}" for k in sorted(versions))
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:20]
    return f"ig:{kind}:{version_part}:{digest}"


class Cache:
    def __init__(self, namespace: str, url: str | None = None) -> None:
        self.namespace = namespace
        self.url = url if url is not None else settings.env("REDIS_URL")
        self._memory: dict[str, tuple[float, str]] = {}
        self._redis: Any = None
        self.hits = 0
        self.misses = 0
        if self.url:
            try:
                import redis.asyncio as redis_asyncio

                self._redis = redis_asyncio.from_url(self.url, socket_timeout=1.0, socket_connect_timeout=1.0)
            except Exception as exc:  # noqa: BLE001
                log.warning("redis unavailable (%s); using memory cache", exc)

    @property
    def backend(self) -> str:
        return "redis" if self._redis is not None else "memory"

    async def ping(self) -> bool:
        if self._redis is None:
            return True
        try:
            return bool(await self._redis.ping())
        except Exception:  # noqa: BLE001
            return False

    async def get_json(self, key: str) -> Any | None:
        raw: str | bytes | None = None
        if self._redis is not None:
            try:
                raw = await self._redis.get(key)
            except Exception as exc:  # noqa: BLE001 - a cache outage is a miss, not an error
                log.warning("redis get failed: %s", exc)
        else:
            entry = self._memory.get(key)
            if entry and entry[0] > time.time():
                raw = entry[1]
            elif entry:
                self._memory.pop(key, None)
        if raw is None:
            self.misses += 1
            CACHE_REQUESTS.inc(namespace=self.namespace, result="miss")
            return None
        self.hits += 1
        CACHE_REQUESTS.inc(namespace=self.namespace, result="hit")
        return json.loads(raw)

    async def set_json(self, key: str, value: Any, ttl: int = 3600) -> None:
        raw = json.dumps(value, default=str)
        if self._redis is not None:
            try:
                await self._redis.set(key, raw, ex=ttl)
                return
            except Exception as exc:  # noqa: BLE001
                log.warning("redis set failed: %s", exc)
        if len(self._memory) > 5000:
            self._memory.clear()
        self._memory[key] = (time.time() + ttl, raw)

    async def delete_prefix(self, prefix: str) -> int:
        if self._redis is not None:
            removed = 0
            async for key in self._redis.scan_iter(match=f"{prefix}*"):
                removed += await self._redis.delete(key)
            return removed
        keys = [k for k in self._memory if k.startswith(prefix)]
        for k in keys:
            self._memory.pop(k, None)
        return len(keys)

    def stats(self) -> dict[str, Any]:
        total = self.hits + self.misses
        return {
            "namespace": self.namespace,
            "backend": self.backend,
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
        }
