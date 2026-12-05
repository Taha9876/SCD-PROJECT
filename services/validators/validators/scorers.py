"""The four scorers. Each gathers its own evidence with its own tools,
computes its features in code, and asks M10 to apply its rubric. A scorer
with no evidence abstains instead of guessing."""

from __future__ import annotations

import asyncio
from typing import Any

from ideagate_common.http import ServiceClient
from ideagate_common.relevance import competitor_floor, relevance_floor
from ideagate_common.schemas import (
    CardKind,
    Dimension,
    DimensionScore,
    EvidenceItem,
    Idea,
    ScoreRequest,
    StudentProfile,
)
from ideagate_common.tracing import Tracer

from . import features as F

tracer = Tracer("validators")


class Context:
    """Data one validation needs from M6/M7, fetched once and shared by the scorers."""

    def __init__(self, idea: Idea, profile: StudentProfile, engine_only: bool = False) -> None:
        self.idea = idea
        self.profile = profile
        self.engine_only = engine_only
        self.kb = ServiceClient("kb", timeout=30)
        self.analyst = ServiceClient("analyst", timeout=30)
        self.scorer = ServiceClient("scorer", timeout=90, retries=1)
        self._ctx: asyncio.Task[dict[str, Any]] | None = None
        self._similar: asyncio.Task[list[dict[str, Any]]] | None = None

    async def idea_context(self) -> dict[str, Any]:
        if self._ctx is None:
            self._ctx = asyncio.ensure_future(self.analyst.post("/idea-context", json={"idea": self.idea.model_dump()}))
        return await self._ctx

    async def similar(self) -> list[dict[str, Any]]:
        if self._similar is None:
            async def go() -> list[dict[str, Any]]:
                body = await self.kb.post("/similar", json={"text": self.idea.as_text(), "top_k": 15})
                return list(body.get("items", []))
            self._similar = asyncio.ensure_future(go())
        return await self._similar

    async def search(self, query: str, kinds: list[CardKind], top_k: int = 8, niches: list[str] | None = None,
                     floor: str = "relevance") -> list[EvidenceItem]:
        body = await self.kb.post("/search", json={
            "query": query[:900], "top_k": top_k,
            "filters": {"kinds": [k.value for k in kinds], "niches": niches or []},
        })
        reranker = body.get("reranker", "")
        cut = competitor_floor(reranker) if floor == "competitor" else relevance_floor(reranker)
        return [EvidenceItem(**i) for i in body["items"] if i["score"] >= cut and "instruction-like" not in i.get("flags", [])]

    async def evidence(self, ids: list[str]) -> list[EvidenceItem]:
        ids = list(dict.fromkeys(i for i in ids if i))
        if not ids:
            return []
        body = await self.kb.post("/evidence/batch", json={"ids": ids})
        return [EvidenceItem(**i) for i in body["items"]]

    def primary_niche(self, ctx: dict[str, Any]) -> dict[str, Any] | None:
        return ctx.get("primary")

    async def score(self, dimension: Dimension, evidence: list[EvidenceItem], features: dict[str, Any]) -> DimensionScore:
        req = ScoreRequest(dimension=dimension, idea=self.idea, profile=self.profile, evidence=evidence,
                           features=features, engine_only=self.engine_only)
        body = await self.scorer.post("/score", json=req.model_dump(mode="json"))
        return DimensionScore(**body)


class DemandScorer:
    name = "demand"
    dimensions = [Dimension.DEMAND_PAIN]

    async def run(self, c: Context) -> dict[str, Any]:
        problem = c.idea.problem or c.idea.one_liner or c.idea.title
        complaints, products, ctx = await asyncio.gather(
            c.search(f"{problem} {c.idea.customer}", [CardKind.COMPLAINT], top_k=8),
            c.search(c.idea.as_text(), [CardKind.PRODUCT, CardKind.REPO], top_k=5),
            c.idea_context(),
        )
        gap_ids = [i for g in ctx.get("gaps", [])[:2] for i in g.get("evidence_ids", [])[:2]]
        gap_ev = [e for e in await c.evidence(gap_ids) if e.card_id not in {x.card_id for x in complaints}]
        evidence = complaints + gap_ev + products
        niche = c.primary_niche(ctx) or {}
        feats = F.demand(evidence, float(niche.get("growth", 0.0)))
        feats["cite_ids"] = [e.evidence_id for e in (complaints + gap_ev)[:3] + products[:1]]
        score = await c.score(Dimension.DEMAND_PAIN, evidence, feats)
        return {"scores": [score], "evidence": {"demand_pain": evidence}}


class CompetitionScorer:
    name = "competition"
    dimensions = [Dimension.COMPETITION, Dimension.DIFFERENTIATION]

    async def run(self, c: Context) -> dict[str, Any]:
        similar, ctx, searched = await asyncio.gather(
            c.similar(), c.idea_context(),
            c.search(c.idea.as_text(), [CardKind.PRODUCT, CardKind.REPO], top_k=12, floor="competitor"))
        niche = c.primary_niche(ctx)
        comp = F.competition(similar, niche, searched)
        diff = F.differentiation(c.idea, similar, ctx.get("gaps", []))
        comp_ev = searched[:6] + [e for e in await c.evidence([s["evidence_id"] for s in similar[:4]])
                                  if e.card_id not in {x.card_id for x in searched}]
        gap_ids = [i for g in ctx.get("gaps", [])[:3] for i in g.get("evidence_ids", [])[:2]]
        diff_ev = await c.evidence(gap_ids + [s["evidence_id"] for s in similar[:2]])
        comp["cite_ids"] = [e.evidence_id for e in comp_ev[: max(2, min(4, comp["n_competitors"]))]]
        diff["cite_ids"] = (gap_ids[:2] + [s["evidence_id"] for s in similar[:1]])
        comp_score, diff_score = await asyncio.gather(
            c.score(Dimension.COMPETITION, comp_ev, comp),
            c.score(Dimension.DIFFERENTIATION, diff_ev, diff),
        )
        return {"scores": [comp_score, diff_score],
                "evidence": {"competition": comp_ev, "differentiation": diff_ev},
                "nearest_products": similar[:5]}


class FeasibilityScorer:
    name = "feasibility"
    dimensions = [Dimension.FEASIBILITY, Dimension.LEARNING]

    async def run(self, c: Context) -> dict[str, Any]:
        comparable, ctx = await asyncio.gather(
            c.search(c.idea.as_text(), [CardKind.REPO, CardKind.PRODUCT], top_k=4), c.idea_context())
        if not comparable:  # the nearest existing products still show the scope of a comparable build
            comparable = await c.evidence([s["evidence_id"] for s in (await c.similar())[:3]])
        niche = c.primary_niche(ctx) or {}
        eff = F.effort(c.idea, c.profile)
        learn = F.learning(c.idea, c.profile, niche.get("status"))
        eff["n_candidates"] = learn["n_candidates"] = len(comparable)
        feas_score, learn_score = await asyncio.gather(
            c.score(Dimension.FEASIBILITY, comparable, eff),
            c.score(Dimension.LEARNING, comparable, learn),
        )
        return {"scores": [feas_score, learn_score], "evidence": {"feasibility": comparable, "learning": comparable},
                "gate_hints": {"est_effort_hours": eff["est_effort_hours"]}}


class RiskScorer:
    name = "risk"
    dimensions = [Dimension.RISK]

    async def run(self, c: Context) -> dict[str, Any]:
        feats = F.risk(c.idea)
        flagged = feats["privacy_flags"] + feats["legal_flags"] + feats["safety_flags"] + feats["platform_flags"]
        if flagged or feats["blockers"]:
            evidence = await c.search(f"{c.idea.title} {feats['risk_summary']}", [CardKind.PRODUCT, CardKind.REPO, CardKind.COMPLAINT], top_k=4)
        else:
            similar = await c.similar()
            evidence = await c.evidence([s["evidence_id"] for s in similar[:3]])
        feats["n_candidates"] = len(evidence)
        score = await c.score(Dimension.RISK, evidence, feats)
        return {"scores": [score], "evidence": {"risk": evidence},
                "gate_hints": {"risk_blockers": feats["blocker_names"]}}


SCORERS = {s.name: s for s in (DemandScorer(), CompetitionScorer(), FeasibilityScorer(), RiskScorer())}


async def run_scorers(idea: Idea, profile: StudentProfile, names: list[str] | None = None,
                      engine_only: bool = False) -> dict[str, Any]:
    ctx = Context(idea, profile, engine_only)
    chosen = [SCORERS[n] for n in (names or list(SCORERS))]

    async def one(scorer: Any) -> dict[str, Any]:
        async with tracer.step("agent_step", agent=f"{scorer.name}_scorer", input=idea.title) as step:
            out = await scorer.run(ctx)
            step.output = {s.dimension.value: s.score for s in out["scores"]}
            return out

    results = await asyncio.gather(*[one(s) for s in chosen])
    merged: dict[str, Any] = {"scores": [], "evidence": {}, "gate_hints": {}, "nearest_products": []}
    for r in results:
        merged["scores"] += r["scores"]
        merged["evidence"].update(r["evidence"])
        merged["gate_hints"].update(r.get("gate_hints", {}))
        merged["nearest_products"] += r.get("nearest_products", [])
    try:
        ctx_data = await ctx.idea_context()
        merged["niche"] = ctx_data.get("primary")
        merged["gaps"] = ctx_data.get("gaps", [])[:4]
    except Exception:  # noqa: BLE001 - context is informative only
        merged["niche"], merged["gaps"] = None, []
    return merged
