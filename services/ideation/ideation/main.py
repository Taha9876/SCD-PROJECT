"""M8 Idea Generator agents service.

POST /ideate              Ideator: ideas citing gap evidence
POST /gap-analyst         Gap Analyst: pain points and missing features from complaints
POST /skeptic             Skeptic (Discover): objections against proposed ideas
POST /skeptic/scores      Skeptic (Validate step 6): objections against strong scores
POST /whatif/proposals    concrete idea changes for the engine's what-would-make-GO targets
"""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel, Field

from ideagate_common.app import create_app
from ideagate_common.schemas import Idea, Objection, StudentProfile

from .agents import analyse_gaps, ideate, skeptic_discover, skeptic_scores, whatif_proposals

app = create_app("ideation", title="M8 Idea Generator agents")


class IdeateRequest(BaseModel):
    profile: StudentProfile
    niches: list[dict[str, Any]] = Field(max_length=12)
    n: int = Field(default=6, ge=1, le=12)
    exclude_gaps: list[str] = Field(default_factory=list)
    avoid_titles: list[str] = Field(default_factory=list)


@app.post("/ideate")
async def ideate_endpoint(req: IdeateRequest) -> dict[str, Any]:
    ideas, mode = await ideate(req.profile, req.niches, req.n, set(req.exclude_gaps), req.avoid_titles)
    return {"ideas": [i.model_dump() for i in ideas], "mode": mode}


class IdeasRequest(BaseModel):
    ideas: list[Idea] = Field(max_length=12)


@app.post("/gap-analyst")
async def gap_analyst(req: IdeasRequest) -> dict[str, Any]:
    ideas = await asyncio.gather(*[analyse_gaps(i) for i in req.ideas])
    return {"ideas": [i.model_dump() for i in ideas]}


@app.post("/skeptic")
async def skeptic(req: IdeasRequest) -> dict[str, Any]:
    results = await asyncio.gather(*[skeptic_discover(i) for i in req.ideas])
    return {"objections": [o.model_dump() for objs in results for o in objs]}


class ScoresSkeptic(BaseModel):
    idea: Idea
    scores: list[dict[str, Any]]
    evidence: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    nearest_products: list[dict[str, Any]] = Field(default_factory=list)


@app.post("/skeptic/scores", response_model=list[Objection])
async def skeptic_on_scores(req: ScoresSkeptic) -> list[Objection]:
    return await skeptic_scores(req.idea, req.scores, req.evidence, req.nearest_products)


class WhatIfRequest(BaseModel):
    idea: Idea
    profile: StudentProfile
    changes: list[dict[str, Any]]
    context: dict[str, Any] = Field(default_factory=dict)


@app.post("/whatif/proposals")
async def proposals(req: WhatIfRequest) -> dict[str, Any]:
    props, mode = await whatif_proposals(req.idea, req.changes, req.context, req.profile)
    return {"proposals": props, "mode": mode}
