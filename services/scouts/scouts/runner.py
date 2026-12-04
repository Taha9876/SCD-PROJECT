"""Run scouts: per-source failure handling, page budgets, delivery to the KB."""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from ideagate_common.http import ServiceClient
from ideagate_common.metrics import REGISTRY

from .base import FetchFailed, PageBudget, RawItemOut, tracer
from .sources import SOURCES

log = logging.getLogger("scouts")
SCOUT_ITEMS = REGISTRY.counter("ideagate_scout_items_total", "Raw items delivered per source")
SCOUT_FAILURES = REGISTRY.counter("ideagate_scout_failures_total", "Source runs that failed")


@dataclass
class SourceReport:
    source: str
    ok: bool
    items: int = 0
    pages: int = 0
    seconds: float = 0.0
    error: str | None = None
    raw_ids: list[str] = field(default_factory=list)


async def deliver(items: list[RawItemOut], scout_run: str, batch: int = 400) -> dict[str, int]:
    totals = {"inserted": 0, "updated": 0, "unchanged": 0}
    kb = ServiceClient("kb", timeout=120, retries=2)
    for start in range(0, len(items), batch):
        body = {"scout_run": scout_run, "items": [i.as_json() for i in items[start : start + batch]]}
        result = await kb.post("/raw", json=body)
        for key in totals:
            totals[key] += int(result.get(key, 0))
    return totals


async def run_source(name: str, *, mode: str = "bulk", query: str | None = None, max_pages: int | None = None,
                     limit: int = 30, scout_run: str | None = None) -> SourceReport:
    scout_run = scout_run or f"scout_{uuid.uuid4().hex[:8]}"
    started = time.perf_counter()
    budget = PageBudget(max_pages)
    source = SOURCES[name]()
    report = SourceReport(source=name, ok=False)
    async with tracer.step("agent_step", agent=f"scout_{name}", tool=mode, input=query or mode) as step:
        try:
            items = await (source.search(query or "", budget, limit) if mode == "search" else source.bulk(budget))
            if items:
                totals = await deliver(items, scout_run)
                step.output = totals
            report.ok = True
            report.items = len(items)
            report.raw_ids = [i.id for i in items]
            SCOUT_ITEMS.inc(len(items), source=name)
        except FetchFailed as exc:
            # An empty or failing source is reported, never fatal for the others.
            report.error = str(exc)[:300]
            SCOUT_FAILURES.inc(source=name)
            log.warning("source %s failed: %s", name, exc)
        report.pages = budget.used
        report.seconds = round(time.perf_counter() - started, 2)
    return report


async def run_many(names: list[str], **kw: Any) -> list[dict[str, Any]]:
    reports = []
    for name in names:
        reports.append(asdict(await run_source(name, **kw)))
    return reports
