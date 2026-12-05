"""M6 Knowledge Base service.

POST /search          hybrid search with filters -> ranked evidence items (cached)
POST /similar         nearest existing products/repos for an idea (competitors, duplicates)
GET  /evidence/{id}   one evidence item;  POST /evidence/batch  many
GET  /cards/{id}      a card with all its sources
POST /embed           embeddings for other KB modules (M7)
POST /raw             raw items from scouts;  POST /ingest/raw  ingest them now
GET  /stats           counts, freshness and coverage
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Any

import numpy as np
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ideagate_common.app import create_app
from ideagate_common.cache import Cache, make_key
from ideagate_common.embedder import get_embedder
from ideagate_common.kbdb import Card, CardSource, get_meta, init_db, session_factory
from ideagate_common.metrics import REGISTRY
from ideagate_common.schemas import CardKind, EvidenceItem, SearchRequest, SearchResponse
from ideagate_common.text import jaccard

from .index import KBIndex

log = logging.getLogger("kb")
SEARCHES = REGISTRY.counter("ideagate_kb_searches_total", "KB searches by mode and cache result")
INDEX_SIZE = REGISTRY.gauge("ideagate_kb_index_chunks", "Chunks in the loaded index")


class State:
    index: KBIndex = KBIndex()
    cache: Cache | None = None
    _lock: asyncio.Lock | None = None
    _lock_loop: asyncio.AbstractEventLoop | None = None

    @property
    def reload_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock, self._lock_loop = asyncio.Lock(), loop
        return self._lock


state = State()


async def reload_index(force: bool = False) -> bool:
    async with state.reload_lock:
        factory = session_factory()
        with factory() as session:
            version = get_meta(session, "index_version", "empty")
        if not force and version == state.index.version:
            return False

        def _build() -> KBIndex:
            with factory() as s:
                return KBIndex.build(s)

        state.index = await asyncio.to_thread(_build)
        INDEX_SIZE.set(state.index.size)
        return True


async def _watch() -> None:
    while True:
        await asyncio.sleep(30)
        try:
            await reload_index()
        except Exception as exc:  # noqa: BLE001 - keep serving the old index
            log.warning("index reload failed: %s", exc)


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    state.cache = Cache("retrieval")
    await reload_index(force=True)
    task = asyncio.create_task(_watch())
    yield
    task.cancel()


def _ready() -> bool:
    return state.index.loaded_at > 0


app = create_app("kb", title="M6 Knowledge Base", ready_check=_ready, lifespan=lifespan)


@app.post("/search", response_model=SearchResponse)
async def search(req: SearchRequest) -> SearchResponse:
    idx = state.index
    key = make_key("search", {"index": idx.version}, req.model_dump(mode="json"))
    if state.cache is not None and (hit := await state.cache.get_json(key)) is not None:
        SEARCHES.inc(mode=req.mode, cache="hit")
        return SearchResponse(**{**hit, "cache_hit": True})
    hits, reranker = await asyncio.to_thread(idx.search, req.query, req.top_k, req.filters, req.mode, req.rerank)
    resp = SearchResponse(query=req.query, items=[idx.evidence(h.idx, h.score) for h in hits], mode=req.mode,
                          reranker=reranker, index_version=idx.version)
    if state.cache is not None:
        await state.cache.set_json(key, resp.model_dump(mode="json"), ttl=3600)
    SEARCHES.inc(mode=req.mode, cache="miss")
    return resp


class SimilarRequest(BaseModel):
    text: str = Field(min_length=3, max_length=4000)
    kinds: list[CardKind] = Field(default_factory=lambda: [CardKind.PRODUCT, CardKind.REPO])
    top_k: int = Field(default=10, ge=1, le=50)
    exclude_card_ids: list[str] = Field(default_factory=list)


@app.post("/similar")
async def similar(req: SimilarRequest) -> dict[str, Any]:
    idx = state.index

    def _run() -> list[dict[str, Any]]:
        heads = [i for i, cid in enumerate(idx.chunk_ids)
                 if cid.endswith("#c0") and idx.kinds[i] in {k.value for k in req.kinds}
                 and idx.card_ids[i] not in req.exclude_card_ids]
        if not heads:
            return []
        if idx.dense_ok:
            q = get_embedder().embed([req.text])[0]
            sims = idx.matrix[heads] @ q
        else:
            bm = idx.bm25(req.text)[heads]
            sims = bm / (bm.max() or 1.0)
        order = np.argsort(-sims, kind="stable")[: req.top_k]
        out = []
        for j in order:
            i = heads[int(j)]
            meta = idx.card_meta.get(idx.card_ids[i], {})
            out.append({
                "card_id": idx.card_ids[i], "evidence_id": idx.chunk_ids[i], "name": meta.get("name", ""),
                "kind": idx.kinds[i], "source": idx.sources[i], "url": meta.get("url", ""),
                "summary": meta.get("summary", ""), "customer": meta.get("customer", ""),
                "signals": meta.get("signals", {}), "niche_id": meta.get("niche_id"),
                "similarity": round(float(sims[int(j)]), 4),
                "lexical_overlap": round(jaccard(req.text, idx.texts[i]), 4),
            })
        return out

    return {"items": await asyncio.to_thread(_run), "index_version": idx.version, "dense": idx.dense_ok}


@app.get("/evidence/{evidence_id}", response_model=EvidenceItem)
async def evidence(evidence_id: str) -> EvidenceItem:
    item = state.index.evidence_by_id(evidence_id)
    if item is None:
        raise HTTPException(404, f"unknown evidence id {evidence_id}")
    return item


class EvidenceBatch(BaseModel):
    ids: list[str] = Field(max_length=200)


@app.post("/evidence/batch")
async def evidence_batch(req: EvidenceBatch) -> dict[str, Any]:
    found, missing = [], []
    for eid in req.ids:
        item = state.index.evidence_by_id(eid)
        if item is None:
            missing.append(eid)
        else:
            found.append(item.model_dump(mode="json"))
    return {"items": found, "missing": missing}


@app.get("/cards/{card_id}")
async def card(card_id: str) -> dict[str, Any]:
    with session_factory()() as session:
        row = session.get(Card, card_id)
        if row is None:
            raise HTTPException(404, "unknown card")
        sources = session.scalars(select(CardSource).where(CardSource.card_id == card_id)).all()
        return {
            "id": row.id, "name": row.name, "summary": row.summary, "problem": row.problem,
            "customer": row.customer, "niche_tags": row.niche_tags, "stage": row.stage, "kind": row.kind,
            "source": row.source, "url": row.url, "published_at": row.published_at, "fetched_at": row.fetched_at,
            "signals": row.signals, "niche_id": row.niche_id, "text": row.text[:2000],
            "sources": [{"platform": s.platform, "url": s.url, "fetched_at": s.fetched_at} for s in sources],
        }


class EmbedRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=256)


@app.post("/embed")
async def embed(req: EmbedRequest) -> dict[str, Any]:
    vecs = await asyncio.to_thread(get_embedder().embed, req.texts)
    return {"embedder": get_embedder().name, "vectors": vecs.round(6).tolist()}


class RawBatch(BaseModel):
    scout_run: str | None = None
    items: list[dict[str, Any]] = Field(max_length=2000)


@app.post("/raw")
async def raw(batch: RawBatch) -> dict[str, int]:
    from ingestion.snapshot import upsert_raw

    def _run() -> dict[str, int]:
        counts = {"inserted": 0, "updated": 0, "unchanged": 0}
        with session_factory()() as session:
            for item in batch.items:
                counts[upsert_raw(session, item, batch.scout_run)] += 1
            session.commit()
        return counts

    return await asyncio.to_thread(_run)


class IngestNow(BaseModel):
    raw_ids: list[str] = Field(min_length=1, max_length=500)


@app.post("/ingest/raw")
async def ingest_now(req: IngestNow) -> dict[str, Any]:
    """On-demand path (deep search): the same pipeline as the M6i job, on a few items."""
    from ingestion.pipeline import ingest

    report = await asyncio.to_thread(ingest, session_factory(), raw_ids=req.raw_ids)
    await reload_index(force=True)
    return report.as_dict()


@app.get("/stats")
async def stats() -> dict[str, Any]:
    from ingestion.freshness import freshness_report

    def _run() -> dict[str, Any]:
        with session_factory()() as session:
            return freshness_report(session)

    report = await asyncio.to_thread(_run)
    report["loaded_index"] = {"version": state.index.version, "chunks": state.index.size,
                              "dense": state.index.dense_ok, "embedder": get_embedder().name}
    report["cache"] = state.cache.stats() if state.cache else None
    return report


@app.get("/version")
async def version() -> dict[str, Any]:
    return {"index_version": state.index.version, "chunks": state.index.size, "embedder": get_embedder().name}


@app.post("/reload")
async def reload() -> dict[str, Any]:
    changed = await reload_index(force=True)
    return {"reloaded": changed, "version": state.index.version, "chunks": state.index.size}
