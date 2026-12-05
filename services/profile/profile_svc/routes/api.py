"""M2 HTTP routes (internal: called by the gateway, orchestrator and M13)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from ideagate_common.schemas import Idea, StudentProfile, Verdict

from ..db import get_session
from ..repositories.store import RunRepo, VerdictRepo
from ..services.core import (
    AuthService,
    Conflict,
    IdeaService,
    NotFound,
    ProfileService,
    RunService,
    Unauthorized,
    VerdictCache,
    VerdictService,
)

router = APIRouter()


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, NotFound):
        return HTTPException(404, str(exc))
    if isinstance(exc, Conflict):
        return HTTPException(409, str(exc))
    if isinstance(exc, Unauthorized):
        return HTTPException(401, str(exc))
    raise exc


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


@router.post("/users/register", status_code=201)
def register(body: Credentials, s: Session = Depends(get_session)) -> dict[str, str]:
    try:
        user_id = AuthService(s).register(body.email, body.password)
        s.commit()  # visible before the response leaves, not after
        return {"user_id": user_id}
    except Conflict as exc:
        raise _http(exc) from exc


@router.post("/users/verify")
def verify(body: Credentials, s: Session = Depends(get_session)) -> dict[str, str]:
    try:
        return {"user_id": AuthService(s).verify(body.email, body.password)}
    except Unauthorized as exc:
        raise _http(exc) from exc


@router.get("/profiles/{user_id}", response_model=StudentProfile)
def get_profile(user_id: str, s: Session = Depends(get_session)) -> StudentProfile:
    try:
        return ProfileService(s).get(user_id)
    except NotFound as exc:
        raise _http(exc) from exc


@router.put("/profiles/{user_id}", response_model=StudentProfile)
def put_profile(user_id: str, body: StudentProfile, s: Session = Depends(get_session)) -> StudentProfile:
    try:
        updated = ProfileService(s).update(user_id, body)
        s.commit()
        return updated
    except NotFound as exc:
        raise _http(exc) from exc


class NewIdea(BaseModel):
    user_id: str
    idea: Idea
    note: str = ""


@router.post("/ideas", status_code=201)
def create_idea(body: NewIdea, s: Session = Depends(get_session)) -> dict[str, Any]:
    out = IdeaService(s).create(body.user_id, body.idea, body.note)
    s.commit()
    return out


@router.get("/ideas")
def list_ideas(user_id: str, s: Session = Depends(get_session)) -> list[dict[str, Any]]:
    return IdeaService(s).list_for_user(user_id)


@router.get("/ideas/{idea_id}")
def get_idea(idea_id: str, s: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return IdeaService(s).get(idea_id)
    except NotFound as exc:
        raise _http(exc) from exc


class NewVersion(BaseModel):
    idea: Idea
    note: str = Field(default="", max_length=500)


@router.post("/ideas/{idea_id}/versions", status_code=201)
def add_version(idea_id: str, body: NewVersion, s: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        out = IdeaService(s).add_version(idea_id, body.idea, body.note)
        s.commit()
        return out
    except NotFound as exc:
        raise _http(exc) from exc


@router.get("/ideas/{idea_id}/versions/{version}")
def get_version(idea_id: str, version: int, s: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return IdeaService(s).version(idea_id, version)
    except NotFound as exc:
        raise _http(exc) from exc


class Turn(BaseModel):
    role: str = Field(max_length=20)
    text: str = Field(max_length=4000)


@router.post("/conversations/{idea_id}/turns", status_code=201)
def add_turn(idea_id: str, body: Turn, s: Session = Depends(get_session)) -> dict[str, str]:
    IdeaService(s).add_turn(idea_id, body.role, body.text)
    s.commit()
    return {"status": "ok"}


class StoreVerdict(BaseModel):
    idea_id: str
    version: int
    verdict: Verdict
    stage: str = "final"
    card: dict[str, Any] = Field(default_factory=dict)  # evidence, objections, proposals shown on the card


@router.post("/verdicts", status_code=201)
def store_verdict(body: StoreVerdict, s: Session = Depends(get_session)) -> dict[str, int]:
    try:
        verdict_id = VerdictService(s).store(body.idea_id, body.version, body.verdict, body.stage, body.card)
        s.commit()
        return {"verdict_id": verdict_id}
    except NotFound as exc:
        raise _http(exc) from exc


@router.get("/verdicts/stats")
def verdict_stats(since: datetime | None = None, until: datetime | None = None,
                  s: Session = Depends(get_session)) -> dict[str, int]:
    return VerdictRepo(s).distribution(since, until)


class RunUpsert(BaseModel):
    user_id: str | None = None
    kind: str | None = None
    status: str | None = None
    idea_id: str | None = None
    summary: dict[str, Any] | None = None
    cost_usd: float | None = None


@router.put("/runs/{run_id}")
def upsert_run(run_id: str, body: RunUpsert, s: Session = Depends(get_session)) -> dict[str, str]:
    RunRepo(s).upsert(run_id, **{k: v for k, v in body.model_dump().items() if v is not None})
    s.commit()
    return {"run_id": run_id}


@router.get("/runs")
def list_runs(user_id: str, s: Session = Depends(get_session)) -> list[dict[str, Any]]:
    return [{"id": r.id, "kind": r.kind, "status": r.status, "idea_id": r.idea_id, "cost_usd": r.cost_usd,
             "summary": r.summary, "created_at": r.created_at} for r in RunRepo(s).for_user(user_id)]


class ApprovalBody(BaseModel):
    action: str
    decision: str
    estimate_usd: float = 0.0


@router.post("/runs/{run_id}/approvals", status_code=201)
def approval(run_id: str, body: ApprovalBody, s: Session = Depends(get_session)) -> dict[str, str]:
    RunService(s).approval(run_id, body.action, body.decision, body.estimate_usd)
    s.commit()
    return {"status": "recorded"}


class TraceIndexBody(BaseModel):
    cost: float = 0.0
    latency: float = 0.0
    status: str = "ok"
    steps: int = 0


@router.put("/traces-index/{run_id}")
def trace_index(run_id: str, body: TraceIndexBody, s: Session = Depends(get_session)) -> dict[str, str]:
    RunRepo(s).upsert_trace_index(run_id, **body.model_dump())
    s.commit()
    return {"status": "ok"}


# ------------------------------------------------------------------ verdict cache


class CacheKeyParts(BaseModel):
    user_id: str
    idea: dict[str, Any]
    profile_version: int
    rubric_version: str = Field(min_length=1)
    engine_version: str = Field(min_length=1)
    index_version: str = Field(min_length=1)


class CachePut(CacheKeyParts):
    verdict: dict[str, Any]
    ttl: int = Field(default=86400, ge=60, le=7 * 86400)


def _cache() -> VerdictCache:
    from ..main import app

    return VerdictCache(app.state.cache)


@router.post("/cache/verdict/lookup")
async def cache_lookup(body: CacheKeyParts) -> dict[str, Any]:
    vc = _cache()
    key = vc.key(body.idea, body.profile_version, body.rubric_version, body.engine_version, body.index_version, body.user_id)
    hit = await vc.cache.get_json(key)
    return {"hit": hit is not None, "key": key, "verdict": hit}


@router.post("/cache/verdict/store")
async def cache_store(body: CachePut) -> dict[str, Any]:
    vc = _cache()
    key = vc.key(body.idea, body.profile_version, body.rubric_version, body.engine_version, body.index_version, body.user_id)
    await vc.cache.set_json(key, body.verdict, ttl=body.ttl)
    return {"stored": True, "key": key}


@router.get("/cache/stats")
async def cache_stats() -> dict[str, Any]:
    return _cache().cache.stats()
