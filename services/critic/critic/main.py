"""M12 Critic and Guardrails service.

POST /check               claims with evidence ids -> supported or not, per claim
POST /objections/review   Skeptic objections -> accepted only when evidence backs them
POST /rail/input          checks user text before any agent sees it
POST /approval/check      would this step go over the run's budget?
"""

from __future__ import annotations

from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from ideagate_common.app import create_app
from ideagate_common.configfiles import load_yaml
from ideagate_common.http import ServiceClient, ServiceError
from ideagate_common.metrics import REGISTRY
from ideagate_common.schemas import Claim, ClaimCheck, EvidenceItem, Objection
from ideagate_common.tracing import Tracer

from .checks import SUPPORT_THRESHOLD, approval_needed, check_claim, cosine_map, input_rail

app = create_app("critic", title="M12 Critic and Guardrails")
tracer = Tracer("critic")
CLAIMS = REGISTRY.counter("ideagate_claims_checked_total", "Claims checked by outcome")
BLOCKED = REGISTRY.counter("ideagate_blocked_injections_total", "Instruction-like text blocked or flagged")
APPROVALS = REGISTRY.counter("ideagate_approval_checks_total", "Approval checks by outcome")


class CheckRequest(BaseModel):
    claims: list[Claim] = Field(min_length=1, max_length=60)
    threshold: float = Field(default=SUPPORT_THRESHOLD, ge=0.05, le=0.95)


async def _evidence(ids: list[str]) -> dict[str, EvidenceItem]:
    if not ids:
        return {}
    body = await ServiceClient("kb", timeout=30).post("/evidence/batch", json={"ids": sorted(set(ids))[:200]})
    return {i["evidence_id"]: EvidenceItem(**i) for i in body["items"]}


async def _cosines(claims: list[Claim], evidence: dict[str, EvidenceItem]) -> dict[str, dict[str, float]]:
    if not claims or not evidence:
        return {}
    try:
        ev_ids = list(evidence)
        texts = [c.text for c in claims] + [evidence[i].quote for i in ev_ids]
        body = await ServiceClient("kb", timeout=30).post("/embed", json={"texts": texts[:256]})
        vecs = np.array(body["vectors"], dtype=np.float32)
    except ServiceError:
        return {}  # lexical support alone still works
    claim_vecs, ev_vecs = vecs[: len(claims)], vecs[len(claims):]
    return {c.claim_id: cosine_map(claim_vecs[k], ev_ids, ev_vecs) for k, c in enumerate(claims)}


async def run_checks(claims: list[Claim], threshold: float = SUPPORT_THRESHOLD) -> list[ClaimCheck]:
    async with tracer.step("decision", agent="critic", tool="claim_check", input=[c.text[:120] for c in claims]) as step:
        evidence = await _evidence([i for c in claims for i in c.evidence_ids])
        cos = await _cosines(claims, evidence)
        results = [check_claim(c, evidence, cos.get(c.claim_id), threshold) for c in claims]
        for r in results:
            CLAIMS.inc(outcome="supported" if r.supported else "unsupported")
            if r.flagged_ids:
                BLOCKED.inc(len(r.flagged_ids), where="evidence")
        step.output = {r.claim_id: r.supported for r in results}
        return results


@app.post("/check", response_model=list[ClaimCheck])
async def check(req: CheckRequest) -> list[ClaimCheck]:
    return await run_checks(req.claims, req.threshold)


class ObjectionReview(BaseModel):
    objections: list[Objection] = Field(max_length=60)


@app.post("/objections/review", response_model=list[Objection])
async def review_objections(req: ObjectionReview) -> list[Objection]:
    """Keep only objections the evidence backs; the rest are discarded (description 5.3)."""
    if not req.objections:
        return []
    claims = [Claim(claim_id=o.objection_id, text=o.text, evidence_ids=o.evidence_ids, dimension=o.dimension)
              for o in req.objections]
    checks = {c.claim_id: c for c in await run_checks(claims)}
    out = []
    for o in req.objections:
        c = checks[o.objection_id]
        out.append(o.model_copy(update={"accepted": c.supported}))
    return out


class RailRequest(BaseModel):
    text: str = Field(max_length=20_000)
    kind: str = Field(default="idea", max_length=20)


@app.post("/rail/input")
async def rail(req: RailRequest) -> dict[str, Any]:
    result = input_rail(req.text)
    if not result.allowed and any("instructions" in i for i in result.issues):
        BLOCKED.inc(where="input")
    return result.as_dict()


class ApprovalRequest(BaseModel):
    spent_usd: float = Field(ge=0)
    estimate_usd: float = Field(ge=0)
    budget_usd: float | None = Field(default=None, ge=0)


@app.post("/approval/check")
async def approval(req: ApprovalRequest) -> dict[str, Any]:
    budget = req.budget_usd if req.budget_usd is not None else float(load_yaml("budgets.yaml")["run"]["max_cost_usd"])
    out = approval_needed(req.spent_usd, req.estimate_usd, budget)
    APPROVALS.inc(outcome="ask" if out["needs_approval"] else "ok")
    return out
