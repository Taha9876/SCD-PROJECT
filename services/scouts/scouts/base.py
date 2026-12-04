"""Common scout plumbing: fetch through M5 and hand raw items to the KB."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urlencode

from ideagate_common.http import ServiceClient, ServiceError
from ideagate_common.tracing import Tracer

tracer = Tracer("scouts")


@dataclass
class RawItemOut:
    source: str
    external_id: str
    url: str
    payload: dict[str, Any]
    fetched_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def id(self) -> str:
        return f"{self.source}:{self.external_id}"

    def as_json(self) -> dict[str, Any]:
        body = json.dumps(self.payload, sort_keys=True, default=str)
        return {
            "id": self.id, "source": self.source, "external_id": self.external_id, "url": self.url,
            "payload": self.payload, "payload_hash": hashlib.sha256(body.encode()).hexdigest(),
            "fetched_at": self.fetched_at.isoformat(),
        }


class FetchFailed(Exception):
    pass


class PageBudget:
    def __init__(self, max_pages: int | None = None) -> None:
        self.max_pages = max_pages
        self.used = 0

    def take(self) -> bool:
        if self.max_pages is not None and self.used >= self.max_pages:
            return False
        self.used += 1
        return True


async def fetch_json(url: str, params: dict[str, Any] | None = None, *, purpose: str, max_bytes: int = 5_000_000) -> Any:
    full = f"{url}?{urlencode(params, safe=':,<>=()')}" if params else url
    async with tracer.step("tool_call", agent=f"scout_{purpose}", tool="m5_fetch", input=full) as step:
        try:
            resp = await ServiceClient("tools", timeout=90, retries=1).post(
                "/fetch", json={"url": full, "format": "json", "purpose": purpose, "max_bytes": max_bytes}
            )
        except ServiceError as exc:
            raise FetchFailed(f"{purpose}: {exc}") from exc
        step.cache_hit = bool(resp.get("from_cache"))
        step.output = {"status": resp.get("status"), "sanitized": resp.get("sanitized_segments", 0)}
        if resp.get("status", 500) >= 400:
            raise FetchFailed(f"{purpose}: upstream status {resp.get('status')}")
        return resp.get("content")


class Source(Protocol):
    name: str

    async def bulk(self, budget: PageBudget) -> list[RawItemOut]: ...

    async def search(self, query: str, budget: PageBudget, limit: int = 30) -> list[RawItemOut]: ...
