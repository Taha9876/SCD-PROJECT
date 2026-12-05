"""M1 API Gateway: the only entrance (login, rate limits, input validation).

Public endpoints follow guide Section 3. The UI (nginx) proxies /api/* here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import Depends, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, EmailStr, Field

from ideagate_common import settings
from ideagate_common.app import create_app
from ideagate_common.http import ServiceClient, ServiceError
from ideagate_common.schemas import Idea, StudentProfile

from .security import current_user, issue, limit

app = create_app("gateway", title="IdeaGate API Gateway")
origins = [o.strip() for o in (settings.env("CORS_ORIGINS", "") or "").split(",") if o.strip()]
if origins:  # only needed when the UI is served from another origin (local dev)
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])


def svc(name: str, timeout: float = 30) -> ServiceClient:
    return ServiceClient(name, timeout=timeout, retries=1)


def upstream(exc: ServiceError) -> HTTPException:
    status = exc.status if 400 <= exc.status < 500 else 502
    return HTTPException(status, exc.detail if status < 500 else f"{exc.service} is unavailable")


def as_user(user: str) -> dict[str, str]:
    return {"X-User-Id": user}


# ---------------------------------------------------------------- auth


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


@app.post("/auth/register", status_code=201, dependencies=[Depends(limit("auth"))])
async def register(body: Credentials) -> dict[str, Any]:
    try:
        created = await svc("profile").post("/users/register", json=body.model_dump())
    except ServiceError as exc:
        raise upstream(exc) from exc
    return issue(created["user_id"])


@app.post("/auth/login", dependencies=[Depends(limit("auth"))])
async def login(body: Credentials) -> dict[str, Any]:
    try:
        found = await svc("profile").post("/users/verify", json=body.model_dump())
    except ServiceError as exc:
        raise upstream(exc) from exc
    return issue(found["user_id"])


# ---------------------------------------------------------------- profile


@app.get("/profile", response_model=StudentProfile, dependencies=[Depends(limit("default"))])
async def get_profile(user: str = Depends(current_user)) -> Any:
    try:
        return await svc("profile").get(f"/profiles/{user}")
    except ServiceError as exc:
        raise upstream(exc) from exc


@app.put("/profile", response_model=StudentProfile, dependencies=[Depends(limit("default"))])
async def put_profile(body: StudentProfile, user: str = Depends(current_user)) -> Any:
    try:
        return await svc("profile").put(f"/profiles/{user}", json={**body.model_dump(mode="json"), "user_id": user})
    except ServiceError as exc:
        raise upstream(exc) from exc


# ---------------------------------------------------------------- runs


class DiscoverBody(BaseModel):
    wish: str | None = Field(default=None, max_length=400)
    n: int = Field(default=3, ge=1, le=6)


class ValidateBody(BaseModel):
    idea: Idea
    ask_questions: bool = True
    deep_search: bool = True


@app.post("/discover", status_code=202, dependencies=[Depends(limit("runs"))])
async def discover(body: DiscoverBody, user: str = Depends(current_user)) -> Any:
    try:
        return await svc("orchestrator").post("/runs/discover", json=body.model_dump(), headers=as_user(user))
    except ServiceError as exc:
        raise upstream(exc) from exc


@app.post("/validate", status_code=202, dependencies=[Depends(limit("runs"))])
async def validate(body: ValidateBody, user: str = Depends(current_user)) -> Any:
    idea = body.idea.model_copy(update={"source": "own", "id": None, "gap_evidence_ids": []})
    try:
        return await svc("orchestrator").post("/runs/validate", json={
            "idea": idea.model_dump(mode="json"), "ask_questions": body.ask_questions,
            "deep_search": body.deep_search}, headers=as_user(user))
    except ServiceError as exc:
        raise upstream(exc) from exc


@app.get("/runs", dependencies=[Depends(limit("default"))])
async def runs(user: str = Depends(current_user)) -> Any:
    return await svc("profile").get("/runs", params={"user_id": user})


@app.get("/runs/{run_id}", dependencies=[Depends(limit("default"))])
async def run_status(run_id: str, user: str = Depends(current_user)) -> Any:
    try:
        return await svc("orchestrator").get(f"/runs/{run_id}", headers=as_user(user))
    except ServiceError as exc:
        raise upstream(exc) from exc


@app.get("/runs/{run_id}/events")
async def run_events(run_id: str, request: Request, after: int = 0, user: str = Depends(current_user)) -> StreamingResponse:
    """Live progress as server-sent events, relayed from the orchestrator."""
    client = ServiceClient("orchestrator")

    async def relay() -> AsyncIterator[bytes]:
        try:
            async for line in client.stream_lines(f"/runs/{run_id}/events", params={"after": after},
                                                  headers=as_user(user)):
                if await request.is_disconnected():
                    return
                yield (line + "\n").encode()
        except ServiceError as exc:
            yield f"event: error\ndata: {{\"detail\": \"{exc.status}\"}}\n\n".encode()

    return StreamingResponse(relay(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/runs/{run_id}/events/list", dependencies=[Depends(limit("default"))])
async def run_events_list(run_id: str, after: int = 0, user: str = Depends(current_user)) -> Any:
    """Polling fallback for clients that cannot keep an event stream open."""
    try:
        return await svc("orchestrator").get(f"/runs/{run_id}/events/list", params={"after": after},
                                             headers=as_user(user))
    except ServiceError as exc:
        raise upstream(exc) from exc


class AnswerBody(BaseModel):
    answer: str = Field(min_length=1, max_length=200)


@app.post("/runs/{run_id}/answer", dependencies=[Depends(limit("default"))])
async def answer(run_id: str, body: AnswerBody, user: str = Depends(current_user)) -> Any:
    try:
        return await svc("orchestrator").post(f"/runs/{run_id}/answer", json=body.model_dump(), headers=as_user(user))
    except ServiceError as exc:
        raise upstream(exc) from exc


class ApproveBody(BaseModel):
    approve: bool


@app.post("/runs/{run_id}/approve", dependencies=[Depends(limit("default"))])
async def approve(run_id: str, body: ApproveBody, user: str = Depends(current_user)) -> Any:
    try:
        return await svc("orchestrator").post(f"/runs/{run_id}/approve", json=body.model_dump(), headers=as_user(user))
    except ServiceError as exc:
        raise upstream(exc) from exc


# ---------------------------------------------------------------- ideas


async def _owned_idea(idea_id: str, user: str) -> dict[str, Any]:
    try:
        idea = await svc("profile").get(f"/ideas/{idea_id}")
    except ServiceError as exc:
        raise upstream(exc) from exc
    if idea["user_id"] != user:
        raise HTTPException(404, "unknown idea")
    return idea


@app.get("/ideas", dependencies=[Depends(limit("default"))])
async def ideas(user: str = Depends(current_user)) -> Any:
    return await svc("profile").get("/ideas", params={"user_id": user})


@app.get("/ideas/{idea_id}", dependencies=[Depends(limit("default"))])
async def idea(idea_id: str, user: str = Depends(current_user)) -> Any:
    return await _owned_idea(idea_id, user)


@app.get("/ideas/{idea_id}/versions", dependencies=[Depends(limit("default"))])
async def idea_versions(idea_id: str, user: str = Depends(current_user)) -> Any:
    return (await _owned_idea(idea_id, user))["versions"]


class ChallengeBody(BaseModel):
    version: int = Field(ge=1)
    dimension: Literal["demand_pain", "competition", "differentiation", "feasibility", "risk", "learning"]
    claim: str | None = Field(default=None, max_length=2000)


@app.post("/ideas/{idea_id}/challenge", dependencies=[Depends(limit("runs"))])
async def challenge(idea_id: str, body: ChallengeBody, user: str = Depends(current_user)) -> Any:
    await _owned_idea(idea_id, user)
    try:
        return await svc("orchestrator", timeout=60).post(f"/ideas/{idea_id}/challenge", json=body.model_dump(),
                                                          headers=as_user(user))
    except ServiceError as exc:
        raise upstream(exc) from exc


class WhatIfBody(BaseModel):
    version: int = Field(ge=1)
    proposal_id: str = Field(min_length=3, max_length=40)


@app.post("/ideas/{idea_id}/whatif", status_code=202, dependencies=[Depends(limit("runs"))])
async def whatif(idea_id: str, body: WhatIfBody, user: str = Depends(current_user)) -> Any:
    idea = await _owned_idea(idea_id, user)
    version = next((v for v in idea["versions"] if v["version"] == body.version), None)
    card = ((version or {}).get("verdict") or {}).get("card") or {}
    proposal = next((p for p in card.get("proposals", []) if p.get("proposal_id") == body.proposal_id), None)
    if proposal is None:
        raise HTTPException(404, "unknown proposal for this version")
    try:
        return await svc("orchestrator").post("/runs/whatif", json={"idea_id": idea_id, "version": body.version,
                                                                    "proposal": proposal}, headers=as_user(user))
    except ServiceError as exc:
        raise upstream(exc) from exc


@app.get("/compare", dependencies=[Depends(limit("default"))])
async def compare(a: str, b: str, user: str = Depends(current_user)) -> Any:
    await _owned_idea(a, user)
    await _owned_idea(b, user)
    try:
        return await svc("orchestrator").get("/compare", params={"a": a, "b": b}, headers=as_user(user))
    except ServiceError as exc:
        raise upstream(exc) from exc


# ---------------------------------------------------------------- read-only knowledge and ops views


@app.get("/evidence/{evidence_id}", dependencies=[Depends(limit("default"))])
async def evidence(evidence_id: str, user: str = Depends(current_user)) -> Any:
    try:
        return await svc("kb").get(f"/evidence/{evidence_id}")
    except ServiceError as exc:
        raise upstream(exc) from exc


@app.get("/niches", dependencies=[Depends(limit("default"))])
async def niches(status: str | None = None, user: str = Depends(current_user)) -> Any:
    params = {"status": status} if status else None
    return await svc("analyst").get("/niches", params=params)


@app.get("/ops/dashboard", dependencies=[Depends(limit("default"))])
async def ops_dashboard(user: str = Depends(current_user)) -> Any:
    return await svc("agentops").get("/dashboard/data")


@app.get("/ops/runs/{run_id}/trace", dependencies=[Depends(limit("default"))])
async def ops_trace(run_id: str, user: str = Depends(current_user)) -> Any:
    mine = {r["id"] for r in await svc("profile").get("/runs", params={"user_id": user})}
    if run_id not in mine:
        raise HTTPException(404, "unknown run")
    try:
        return await svc("agentops").get(f"/runs/{run_id}/trace")
    except ServiceError as exc:
        raise upstream(exc) from exc
