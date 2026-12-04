"""M4 Scouts service: on-demand scouting (deep search) and manual bulk runs.

Scheduled runs use the same code through ``python -m scouts.cli`` in a
Kubernetes CronJob. Every request leaves through M5; this pod has no route
to the internet (NetworkPolicy).
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import BackgroundTasks, HTTPException
from pydantic import BaseModel, Field

from ideagate_common.app import create_app
from ideagate_common.http import ServiceClient

from .runner import run_many, run_source
from .sources import SOURCES

app = create_app("scouts", title="M4 Scout agents")
app.state.last_bulk: list[dict[str, Any]] = []


class SearchRequest(BaseModel):
    query: str = Field(min_length=3, max_length=200)
    sources: list[Literal["hn", "github", "yc"]] = Field(default_factory=lambda: ["hn", "github", "yc"])
    max_pages: int = Field(default=12, ge=1, le=40)
    ingest: bool = True


@app.post("/search")
async def deep_search(req: SearchRequest) -> dict[str, Any]:
    """Live search on each source for one idea, then ingest the results right away."""
    per_source = max(1, req.max_pages // len(req.sources))
    reports = await asyncio.gather(*[
        run_source(s, mode="search", query=req.query, max_pages=per_source) for s in req.sources
    ])
    raw_ids = [rid for r in reports for rid in r.raw_ids]
    ingested: dict[str, Any] = {}
    if req.ingest and raw_ids:
        ingested = await ServiceClient("kb", timeout=180).post("/ingest/raw", json={"raw_ids": raw_ids})
    return {
        "query": req.query,
        "pages": sum(r.pages for r in reports),
        "sources": [{"source": r.source, "ok": r.ok, "items": r.items, "error": r.error} for r in reports],
        "ingested": ingested,
    }


@app.post("/scout/{source}")
async def bulk(source: str, background: BackgroundTasks, max_pages: int | None = None) -> dict[str, Any]:
    if source not in SOURCES and source != "all":
        raise HTTPException(404, f"unknown source {source}")
    names = list(SOURCES) if source == "all" else [source]

    async def job() -> None:
        app.state.last_bulk = await run_many(names, mode="bulk", max_pages=max_pages)

    background.add_task(job)
    return {"started": names}


@app.get("/scout/last")
async def last() -> list[dict[str, Any]]:
    return [{k: v for k, v in r.items() if k != "raw_ids"} for r in app.state.last_bulk]
