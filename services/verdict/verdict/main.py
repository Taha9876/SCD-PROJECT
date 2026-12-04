"""M11 Verdict Engine service.

POST /verdict      six scores + profile + gate inputs -> verdict JSON
POST /whatif       same, plus score/gate changes -> verdict of the changed idea
POST /preview      several variants at once (used to decide which clarifying
                   questions are worth asking: only those that change the verdict)
POST /challenge/apply   accepted objections -> adjusted scores
GET  /config       the active rules and their version
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field

from ideagate_common.app import create_app
from ideagate_common.configfiles import config_version, find_dir, load_yaml, rubric_set_version
from ideagate_common.metrics import REGISTRY
from ideagate_common.schemas import (
    DimensionScore,
    GateInputs,
    Objection,
    Verdict,
    VerdictLabel,
    VerdictRequest,
)

from .engine import EngineConfig, WeightsError, apply_objections, evaluate

VERDICTS = REGISTRY.counter("ideagate_verdicts_total", "Verdicts computed by label and stability")


def load_config() -> EngineConfig:
    return EngineConfig.from_dict(load_yaml("verdict.yaml"), config_hash=config_version("verdict.yaml"))


def _rubric_set() -> str:
    try:
        return rubric_set_version()
    except FileNotFoundError:
        return "unknown"


def _ready() -> bool:
    find_dir("config")
    load_config()
    return True


app = create_app("verdict", title="M11 Verdict Engine", ready_check=_ready)


def _evaluate(req: VerdictRequest) -> Verdict:
    cfg = load_config()
    try:
        verdict = evaluate(
            req.scores, req.profile, req.gate_inputs, cfg,
            weights_override=req.weights, idea_id=req.idea_id, version=req.version,
            run_id=req.run_id, rubric_set=_rubric_set(),
        )
    except WeightsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    VERDICTS.inc(verdict=verdict.verdict.value, stability=verdict.stability.value)
    return verdict


@app.post("/verdict", response_model=Verdict)
async def verdict_endpoint(req: VerdictRequest) -> Verdict:
    return _evaluate(req)


class ScoreChange(BaseModel):
    dimension: str
    to_score: float = Field(ge=0, le=5)


class WhatIfRequest(VerdictRequest):
    score_changes: list[ScoreChange] = Field(default_factory=list)
    gate_changes: dict[str, Any] = Field(default_factory=dict)


class WhatIfResponse(BaseModel):
    before: Verdict
    after: Verdict


@app.post("/whatif", response_model=WhatIfResponse)
async def whatif_endpoint(req: WhatIfRequest) -> WhatIfResponse:
    before = _evaluate(req)
    scores = [s.model_copy(deep=True) for s in req.scores]
    for change in req.score_changes:
        for s in scores:
            if s.dimension.value == change.dimension:
                s.score = change.to_score
                s.abstained = False
    gate_inputs = req.gate_inputs.model_copy(update=req.gate_changes)
    after = _evaluate(req.model_copy(update={"scores": scores, "gate_inputs": gate_inputs}))
    return WhatIfResponse(before=before, after=after)


class PreviewRequest(BaseModel):
    variants: list[VerdictRequest] = Field(min_length=1, max_length=20)


@app.post("/preview")
async def preview_endpoint(req: PreviewRequest) -> dict[str, list[dict[str, Any]]]:
    out = []
    for variant in req.variants:
        v = _evaluate(variant)
        out.append({"verdict": v.verdict.value, "score": v.score, "stability": v.stability.value})
    return {"results": out}


class ChallengeApply(BaseModel):
    scores: list[DimensionScore]
    objections: list[Objection]


@app.post("/challenge/apply", response_model=list[DimensionScore])
async def challenge_apply(req: ChallengeApply) -> list[DimensionScore]:
    return apply_objections(req.scores, req.objections, load_config())


@app.get("/config")
async def config_endpoint() -> dict[str, Any]:
    cfg = load_config()
    return {
        "engine_version": cfg.engine_version,
        "config_hash": cfg.config_hash,
        "rubric_set": _rubric_set(),
        "weights_version": cfg.weights_version,
        "presets": cfg.presets,
        "thresholds": cfg.thresholds,
        "min_confidence": cfg.min_confidence,
        "labels": [v.value for v in VerdictLabel],
        "gate_inputs_schema": GateInputs.model_json_schema(),
    }
