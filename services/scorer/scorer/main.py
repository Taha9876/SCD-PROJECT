"""M10 Scoring Model service.

POST /score     rubric + idea + evidence (+ features) -> dimension score JSON
GET  /backends  which backends are configured, in fallback order
"""

from __future__ import annotations

from typing import Any

from ideagate_common.app import create_app
from ideagate_common.configfiles import find_dir
from ideagate_common.schemas import DimensionScore, ScoreRequest

from .backends import Scorer
from .rubric_engine import ENGINE_MODEL

app = create_app("scorer", title="M10 Scoring Model", ready_check=lambda: bool(find_dir("rubrics")))
app.state.scorer = Scorer()


@app.post("/score", response_model=DimensionScore)
async def score(req: ScoreRequest) -> DimensionScore:
    return await app.state.scorer.score(req)


@app.get("/backends")
async def backends() -> dict[str, Any]:
    order = [{"name": b.name, "configured": b.configured} for b in app.state.scorer.backends]
    order.append({"name": "rubric-engine", "configured": True, "model": ENGINE_MODEL})
    return {"order": order}
