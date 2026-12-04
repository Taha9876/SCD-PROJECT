"""M9 Validation agents service.

POST /scores    run the four scorers in parallel (or only the named ones:
                "re-run only what changed") -> six dimension scores with
                evidence, features and gate hints
GET  /scorers   the scorers, their dimensions and rubric versions
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from ideagate_common.app import create_app
from ideagate_common.configfiles import rubric_id
from ideagate_common.schemas import Idea, StudentProfile

from .scorers import SCORERS, run_scorers

app = create_app("validators", title="M9 Validation agents")


class ScoresRequest(BaseModel):
    idea: Idea
    profile: StudentProfile
    scorers: list[Literal["demand", "competition", "feasibility", "risk"]] | None = None
    engine_only: bool = False


@app.post("/scores")
async def scores(req: ScoresRequest) -> dict[str, Any]:
    out = await run_scorers(req.idea, req.profile, req.scorers, req.engine_only)
    out["scores"] = [s.model_dump(mode="json") for s in out["scores"]]
    out["evidence"] = {k: [e.model_dump(mode="json") for e in v] for k, v in out["evidence"].items()}
    return out


@app.get("/scorers")
async def scorers() -> dict[str, Any]:
    return {"scorers": [{"name": s.name, "dimensions": [d.value for d in s.dimensions],
                         "rubrics": [rubric_id(d.value) for d in s.dimensions]} for s in SCORERS.values()]}


class Ping(BaseModel):
    ok: bool = Field(default=True)
