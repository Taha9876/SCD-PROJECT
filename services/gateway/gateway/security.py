"""Login tokens and rate limits for the gateway."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ideagate_common import settings
from ideagate_common.context import user_id_var
from ideagate_common.metrics import REGISTRY

TOKEN_HOURS = 12
RATE_LIMITED = REGISTRY.counter("ideagate_rate_limited_total", "Requests refused by the gateway rate limiter")
bearer = HTTPBearer(auto_error=False)


def secret() -> str:
    value = settings.require_env("JWT_SECRET")
    if len(value) < 16:
        raise RuntimeError("JWT_SECRET must be at least 16 characters")
    return value


def issue(user_id: str) -> dict[str, Any]:
    exp = int(time.time()) + TOKEN_HOURS * 3600
    token = jwt.encode({"sub": user_id, "exp": exp, "iss": "ideagate"}, secret(), algorithm="HS256")
    return {"access_token": token, "token_type": "bearer", "expires_at": exp, "user_id": user_id}


def decode(token: str) -> str:
    try:
        payload = jwt.decode(token, secret(), algorithms=["HS256"], issuer="ideagate")
    except jwt.PyJWTError as exc:
        raise HTTPException(401, "invalid or expired token") from exc
    return str(payload["sub"])


async def current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    token = creds.credentials if creds else request.query_params.get("token")  # EventSource cannot send headers
    if not token:
        raise HTTPException(401, "login required")
    user_id = decode(token)
    user_id_var.set(user_id)
    return user_id


@dataclass
class Rule:
    name: str
    per_minute: int


RULES = {"default": Rule("default", 240), "runs": Rule("runs", 12), "auth": Rule("auth", 10)}


class RateLimiter:
    """Fixed one-minute windows per key; Redis when configured so every gateway replica shares them."""

    def __init__(self) -> None:
        self.url = settings.env("REDIS_URL")
        self._redis: Any = None
        if self.url:
            import redis.asyncio as redis_asyncio

            self._redis = redis_asyncio.from_url(self.url, socket_timeout=0.5, socket_connect_timeout=0.5)
        self._memory: dict[str, tuple[int, int]] = {}

    async def hit(self, key: str, rule: Rule) -> tuple[bool, int]:
        window = int(time.time() // 60)
        full = f"ig:rl:{rule.name}:{key}:{window}"
        count = 0
        if self._redis is not None:
            try:
                count = int(await self._redis.incr(full))
                if count == 1:
                    await self._redis.expire(full, 70)
            except Exception:  # noqa: BLE001 - a Redis outage falls back to per-replica limits
                self._redis = None
        if self._redis is None:
            w, c = self._memory.get(full, (window, 0))
            count = c + 1
            self._memory[full] = (window, count)
            if len(self._memory) > 20000:
                self._memory = {k: v for k, v in self._memory.items() if v[0] == window}
        return count <= rule.per_minute, max(0, rule.per_minute - count)


LIMITER = RateLimiter()


def limit(rule_name: str):  # type: ignore[no-untyped-def]
    rule = RULES[rule_name]

    async def dep(request: Request) -> None:
        auth = request.headers.get("authorization", "")
        key = auth[-24:] if auth else (request.client.host if request.client else "unknown")
        ok, _ = await LIMITER.hit(key, rule)
        if not ok:
            RATE_LIMITED.inc(rule=rule.name)
            raise HTTPException(429, f"rate limit: {rule.per_minute} {rule.name} requests per minute", headers={"Retry-After": "60"})

    return dep
