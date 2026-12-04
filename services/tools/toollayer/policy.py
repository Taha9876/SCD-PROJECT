"""Domain allow-list, per-domain rate limits and robots.txt (RFC 9309)."""

from __future__ import annotations

import asyncio
import time
import urllib.robotparser
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from ideagate_common.configfiles import load_yaml


class PolicyError(Exception):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass
class DomainRule:
    host: str
    rate_per_minute: float
    kind: str = "api"
    token_env: str | None = None


def load_policy() -> dict[str, Any]:
    return load_yaml("sources.yaml")


def rule_for(url: str, policy: dict[str, Any] | None = None) -> DomainRule:
    policy = policy or load_policy()
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise PolicyError(403, "only https URLs are allowed")
    host = (parts.hostname or "").lower()
    entry = policy.get("domains", {}).get(host)
    if entry is None:
        raise PolicyError(403, f"domain {host!r} is not on the allow-list")
    return DomainRule(
        host=host,
        rate_per_minute=float(entry.get("rate_per_minute", policy.get("default_rate_per_minute", 20))),
        kind=entry.get("kind", "api"),
        token_env=entry.get("token_env"),
    )


class RateLimiter:
    """Token bucket per domain. Waits (up to ``max_wait``) instead of failing fast."""

    def __init__(self) -> None:
        self._state: dict[str, tuple[float, float]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def acquire(self, host: str, per_minute: float, max_wait: float = 30.0) -> float:
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            capacity = max(1.0, per_minute / 6)  # allow small bursts
            rate = per_minute / 60.0
            tokens, last = self._state.get(host, (capacity, time.monotonic()))
            now = time.monotonic()
            tokens = min(capacity, tokens + (now - last) * rate)
            waited = 0.0
            if tokens < 1.0:
                waited = (1.0 - tokens) / rate
                if waited > max_wait:
                    raise PolicyError(429, f"rate limit for {host}: retry in {waited:.0f}s")
                await asyncio.sleep(waited)
                tokens = 1.0
                now = time.monotonic()
            self._state[host] = (tokens - 1.0, now)
            return waited


class RobotsCache:
    """robots.txt per host, cached for a day. Follows RFC 9309:
    4xx (no file) means everything is allowed; 5xx or unreachable means nothing is."""

    TTL = 86400

    def __init__(self) -> None:
        self._cache: dict[str, tuple[float, urllib.robotparser.RobotFileParser | None, bool]] = {}

    def store(self, host: str, status: int, body: str) -> None:
        if 200 <= status < 300:
            parser = urllib.robotparser.RobotFileParser()
            parser.parse(body.splitlines())
            self._cache[host] = (time.time(), parser, True)
        elif 400 <= status < 500:
            self._cache[host] = (time.time(), None, True)
        else:
            self._cache[host] = (time.time(), None, False)

    def known(self, host: str) -> bool:
        entry = self._cache.get(host)
        return entry is not None and time.time() - entry[0] < self.TTL

    def allowed(self, url: str, user_agent: str) -> bool:
        host = (urlsplit(url).hostname or "").lower()
        entry = self._cache.get(host)
        if entry is None:
            return False
        _, parser, default = entry
        if parser is None:
            return default
        return parser.can_fetch(user_agent, url)
