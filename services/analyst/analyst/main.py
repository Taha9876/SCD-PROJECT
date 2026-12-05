"""M7 Niche and Trend Analyst service.

POST /recompute          re-cluster niches, series, statuses and gaps (also a CronJob after ingestion)
GET  /niches             named niches with status and trend;  GET /niches/{id} with its monthly series
GET  /gaps               gaps that feed M8 and M9
POST /niches/fit         niches that fit a student profile (Discover step 2)
POST /idea-context       nearest niches and gaps for one idea (used by the scorers)
POST /gate-features      numbers for the hard gates: sources, platforms, duplicate candidate
"""

from __future__ import annotations

import asyncio
from typing import Any

import numpy as np
from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ideagate_common.app import create_app
from ideagate_common.http import ServiceClient
from ideagate_common.kbdb import Card, CardSource, Gap, Niche, NicheStat, get_meta, init_db, session_factory
from ideagate_common.schemas import GateInputs, Idea, StudentProfile
from ideagate_common.text import content_words

from .niches import last_months, recompute, trend

DUPLICATE_SIMILARITY = 0.86
STATUS_BONUS = {"rising": 1.0, "flat": 0.45, "saturated": 0.15, "declining": 0.0}


def _ready() -> bool:
    init_db()
    return True


app = create_app("analyst", title="M7 Niche and Trend Analyst", ready_check=_ready)


def _session():  # type: ignore[no-untyped-def]
    return session_factory()()


def _niche_rows(session: Any) -> list[Niche]:
    return list(session.scalars(select(Niche).order_by(Niche.size.desc())))


def _series(session: Any, niche_id: str) -> list[dict[str, Any]]:
    if "all" not in TOTALS:
        TOTALS["all"] = _totals(session)
    rows = {s.month: s for s in session.scalars(select(NicheStat).where(NicheStat.niche_id == niche_id))}
    return [{"month": m, "launches": rows[m].launches if m in rows else 0,
             "mentions": rows[m].mentions if m in rows else 0} for m in last_months()]


def _totals(session: Any) -> list[float]:
    rows = dict(session.execute(select(NicheStat.month, func.sum(NicheStat.launches + NicheStat.mentions))
                                .group_by(NicheStat.month)).all())
    return [float(rows.get(m, 0) or 0) for m in last_months()]


TOTALS: dict[str, list[float]] = {}


def _niche_json(n: Niche, series: list[dict[str, Any]] | None = None, gaps: int | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": n.id, "name": n.name, "keywords": n.keywords[:8], "size": n.size, "status": n.status,
        "trend_slope": n.trend_slope, "launches_12m": n.launches_12m, "mentions_12m": n.mentions_12m,
    }
    if series is not None:
        out["series"] = series
        out["growth"] = trend([s["launches"] + s["mentions"] for s in series], TOTALS.get("all"))[1]
    if gaps is not None:
        out["gaps"] = gaps
    return out


def _gap_json(g: Gap) -> dict[str, Any]:
    return {"id": g.id, "niche_id": g.niche_id, "title": g.title, "statement": g.statement,
            "evidence_ids": g.evidence_ids, "missing_features": g.missing_features,
            "demand": g.demand, "supply": g.supply, "gap_score": g.gap_score}


@app.post("/recompute")
async def recompute_endpoint(k: int | None = None) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with _session() as session:
            out = recompute(session, k).as_dict()
            TOTALS["all"] = _totals(session)
            return out

    return await asyncio.to_thread(_run)


@app.get("/niches")
async def niches(status: str | None = None, limit: int = 100) -> dict[str, Any]:
    with _session() as session:
        gap_counts = dict(session.execute(select(Gap.niche_id, func.count()).group_by(Gap.niche_id)).all())
        rows = [n for n in _niche_rows(session) if status is None or n.status == status][:limit]
        return {"version": get_meta(session, "niches_version"),
                "niches": [_niche_json(n, _series(session, n.id), int(gap_counts.get(n.id, 0))) for n in rows]}


@app.get("/niches/{niche_id}")
async def niche(niche_id: str) -> dict[str, Any]:
    with _session() as session:
        n = session.get(Niche, niche_id)
        if n is None:
            raise HTTPException(404, "unknown niche")
        top = session.scalars(select(Card).where(Card.niche_id == niche_id).limit(12)).all()
        gaps = session.scalars(select(Gap).where(Gap.niche_id == niche_id).order_by(Gap.gap_score.desc())).all()
        out = _niche_json(n, _series(session, niche_id), len(gaps))
        out["examples"] = [{"id": c.id, "name": c.name, "kind": c.kind, "summary": c.summary[:200]} for c in top]
        out["gap_list"] = [_gap_json(g) for g in gaps]
        return out


@app.get("/gaps")
async def gaps(niche_id: str | None = None, limit: int = 50) -> dict[str, Any]:
    with _session() as session:
        q = select(Gap).order_by(Gap.gap_score.desc())
        if niche_id:
            q = q.where(Gap.niche_id == niche_id)
        return {"gaps": [_gap_json(g) for g in session.scalars(q.limit(limit))]}


async def _embed(texts: list[str]) -> np.ndarray:
    body = await ServiceClient("kb", timeout=30).post("/embed", json={"texts": texts})
    return np.array(body["vectors"], dtype=np.float32)


def _centroids(rows: list[Niche]) -> np.ndarray:
    return np.vstack([np.frombuffer(n.centroid, dtype=np.float32) if n.centroid else np.zeros(384, np.float32)
                      for n in rows])


class FitRequest(BaseModel):
    profile: StudentProfile
    wish: str | None = Field(default=None, max_length=400)
    limit: int = Field(default=5, ge=1, le=20)


@app.post("/niches/fit")
async def niches_fit(req: FitRequest) -> dict[str, Any]:
    text = " ".join(filter(None, [req.wish or "", " ".join(req.profile.interests), " ".join(req.profile.learning_goals)]))
    with _session() as session:
        rows = _niche_rows(session)
        if not rows:
            return {"niches": []}
        gap_counts = dict(session.execute(select(Gap.niche_id, func.count()).group_by(Gap.niche_id)).all())
        if text.strip():
            q = (await _embed([text]))[0]
            sims = _centroids(rows) @ q
        else:
            sims = np.full(len(rows), 0.3, dtype=np.float32)
        max_gaps = max(gap_counts.values(), default=1) or 1
        scored = []
        for n, sim in zip(rows, sims.tolist(), strict=True):
            score = 0.6 * sim + 0.25 * STATUS_BONUS.get(n.status, 0.3) + 0.15 * gap_counts.get(n.id, 0) / max_gaps
            scored.append((score, sim, n))
        scored.sort(key=lambda t: (-t[0], t[2].id))
        out = []
        for score, sim, n in scored[: req.limit]:
            top_gaps = session.scalars(select(Gap).where(Gap.niche_id == n.id).order_by(Gap.gap_score.desc()).limit(4)).all()
            item = _niche_json(n, _series(session, n.id), int(gap_counts.get(n.id, 0)))
            item.update({"fit": round(score, 3), "similarity": round(sim, 3), "top_gaps": [_gap_json(g) for g in top_gaps]})
            out.append(item)
        return {"niches": out}


class IdeaContextRequest(BaseModel):
    idea: Idea


@app.post("/idea-context")
async def idea_context(req: IdeaContextRequest) -> dict[str, Any]:
    vec = (await _embed([req.idea.as_text()]))[0]
    with _session() as session:
        rows = _niche_rows(session)
        if not rows:
            return {"niches": [], "gaps": [], "saturation_percentile": 0.0}
        sims = _centroids(rows) @ vec
        order = np.argsort(-sims)[:3]
        launches = sorted(n.launches_12m for n in rows)
        nearest = []
        for i in order.tolist():
            n = rows[i]
            series = _series(session, n.id)
            pct = sum(1 for v in launches if v <= n.launches_12m) / len(launches)
            item = _niche_json(n, series)
            item.update({"similarity": round(float(sims[i]), 3), "saturation_percentile": round(pct, 3)})
            nearest.append(item)
        idea_words = content_words(req.idea.as_text())
        gap_rows = session.scalars(select(Gap).where(Gap.niche_id.in_([n["id"] for n in nearest]))).all()
        matched = []
        for g in gap_rows:
            overlap = len(idea_words & content_words(f"{g.title} {' '.join(g.missing_features)}"))
            if overlap or g.id in req.idea.gap_evidence_ids:
                matched.append({**_gap_json(g), "overlap": overlap})
        matched.sort(key=lambda g: (-g["overlap"], -g["gap_score"]))
        return {"niches": nearest, "gaps": matched[:6], "primary": nearest[0] if nearest else None}


class GateFeaturesRequest(BaseModel):
    idea: Idea
    profile: StudentProfile
    evidence_ids: list[str] = Field(default_factory=list)
    est_effort_hours: float = 0.0
    risk_blockers: list[str] = Field(default_factory=list)


@app.post("/gate-features")
async def gate_features(req: GateFeaturesRequest) -> dict[str, Any]:
    cards = sorted({eid.split("#", 1)[0] for eid in req.evidence_ids if eid})
    with _session() as session:
        platform_rows = session.execute(
            select(CardSource.card_id, CardSource.platform).where(CardSource.card_id.in_(cards))
        ).all() if cards else []
    platforms = sorted({p for _, p in platform_rows})
    similar = await ServiceClient("kb", timeout=30).post("/similar", json={"text": req.idea.as_text(), "top_k": 5})
    top = similar["items"][0] if similar.get("items") else None
    duplicate = top if top and top["similarity"] >= DUPLICATE_SIMILARITY else None
    gi = GateInputs(
        n_sources=len(cards), n_platforms=len(platforms), est_effort_hours=req.est_effort_hours,
        available_hours=req.profile.available_hours, risk_blockers=req.risk_blockers,
        duplicate_of=duplicate["name"] if duplicate else None,
        duplicate_similarity=duplicate["similarity"] if duplicate else (top["similarity"] if top else 0.0),
    )
    return {"gate_inputs": gi.model_dump(), "platforms": platforms, "cards": cards,
            "nearest_products": similar.get("items", [])[:3]}
