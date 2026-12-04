"""M5 Tool Layer service.

POST /fetch       fetch for a scout: allow-list, robots.txt, rate limit, cache, sanitiser
POST /llm/chat    model call for an agent: host allow-list, keys, per-run spend cap
POST /sanitize    run the sanitiser on text (used by tests and M12)
GET  /policy      the active allow-list and limits
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field

from ideagate_common.app import create_app
from ideagate_common.context import run_id_var
from ideagate_common.schemas import FetchRequest, FetchResponse

from .fetcher import Fetcher
from .llm_proxy import ChatRequest, RunSpend, chat
from .policy import PolicyError, load_policy
from .sanitizer import sanitize_text

app = create_app("tools", title="M5 Tool Layer", ready_check=lambda: bool(load_policy()))
app.state.fetcher = Fetcher()
app.state.spend = RunSpend()
app.state.llm_transport = None


@app.post("/fetch", response_model=FetchResponse)
async def fetch(req: FetchRequest) -> FetchResponse:
    try:
        return await app.state.fetcher.fetch(req, run_id_var.get())
    except PolicyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.reason) from exc


@app.post("/llm/chat")
async def llm_chat(req: ChatRequest) -> dict[str, Any]:
    try:
        return await chat(req, run_id_var.get(), app.state.spend, app.state.llm_transport)
    except PolicyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.reason) from exc


class SanitizeRequest(BaseModel):
    text: str = Field(max_length=200_000)


@app.post("/sanitize")
async def sanitize(req: SanitizeRequest) -> dict[str, Any]:
    clean, removed = sanitize_text(req.text)
    return {"text": clean, "removed": removed}


@app.get("/policy")
async def policy() -> dict[str, Any]:
    p = load_policy()
    return {"version": p.get("version"), "domains": p.get("domains", {}), "llm_hosts": p.get("llm_hosts", [])}


@app.get("/runs/{run_id}/usage")
async def run_usage(run_id: str) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "pages": app.state.fetcher.pages_by_run.get(run_id, 0),
        "llm_cost_usd": round(app.state.spend.by_run.get(run_id, 0.0), 6),
    }
