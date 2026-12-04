"""M3 Orchestrator service.

POST /runs/validate | /runs/discover | /runs/whatif   start a run -> run id
GET  /runs/{id}                                     status and result
GET  /runs/{id}/events                              live progress (server-sent events)
POST /runs/{id}/answer | /runs/{id}/approve         resume a paused run
POST /runs/{id}/replay                              re-run a stored run from recorded tool outputs
POST /ideas/{id}/challenge                          U8: re-check one claim; defend or remove it
GET  /compare                                       U9: two ideas on all six dimensions
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ideagate_common.app import create_app
from ideagate_common.context import run_id_var
from ideagate_common.http import ServiceClient, ServiceError
from ideagate_common.schemas import Idea, StudentProfile
from ideagate_common.tracing import SINK, Tracer

from .runtime import REGISTRY_RUNS, Run, execute
from .workflows import discover_workflow, validate_workflow, whatif_workflow

app = create_app("orchestrator", title="M3 Orchestrator")
tracer = Tracer("orchestrator", "supervisor")
WORKFLOWS = {"validate": validate_workflow, "discover": discover_workflow, "whatif": whatif_workflow}


def _user(request: Request) -> str:
    uid = request.headers.get("x-user-id")
    if not uid:
        raise HTTPException(401, "missing user")
    return uid


def _start(kind: str, user_id: str, body: dict[str, Any], replay: dict[str, list[Any]] | None = None) -> Run:
    run = REGISTRY_RUNS.new(kind, user_id, body)
    run.replay = replay

    async def go() -> None:
        await execute(run, WORKFLOWS[kind])
        await SINK.drain()

    run.task = asyncio.create_task(go())
    return run


def _own(run_id: str, request: Request) -> Run:
    run = REGISTRY_RUNS.get(run_id)
    if run is None or run.user_id != _user(request):
        raise HTTPException(404, "unknown run")
    return run


class ValidateBody(BaseModel):
    idea: Idea
    idea_id: str | None = None
    version: int | None = None
    profile: StudentProfile | None = None
    ask_questions: bool = True
    deep_search: bool = True
    use_cache: bool = True


@app.post("/runs/validate", status_code=202)
async def start_validate(body: ValidateBody, request: Request) -> dict[str, str]:
    run = _start("validate", _user(request), body.model_dump(mode="json"))
    return {"run_id": run.id}


class DiscoverBody(BaseModel):
    wish: str | None = Field(default=None, max_length=400)
    n: int = Field(default=3, ge=1, le=6)
    profile: StudentProfile | None = None


@app.post("/runs/discover", status_code=202)
async def start_discover(body: DiscoverBody, request: Request) -> dict[str, str]:
    run = _start("discover", _user(request), body.model_dump(mode="json"))
    return {"run_id": run.id}


class WhatIfBody(BaseModel):
    idea_id: str
    version: int
    proposal: dict[str, Any]


@app.post("/runs/whatif", status_code=202)
async def start_whatif(body: WhatIfBody, request: Request) -> dict[str, str]:
    run = _start("whatif", _user(request), body.model_dump(mode="json"))
    return {"run_id": run.id}


@app.get("/runs/{run_id}")
async def get_run(run_id: str, request: Request) -> dict[str, Any]:
    return _own(run_id, request).public()


@app.get("/runs/{run_id}/events")
async def events(run_id: str, request: Request, after: int = 0) -> StreamingResponse:
    run = _own(run_id, request)
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    backlog = [e for e in run.events if e["seq"] > after]
    finished = run.status in {"done", "failed"} and run.state == "finished"
    if not finished:
        run.subscribers.append(queue)

    async def stream() -> AsyncIterator[bytes]:
        try:
            for e in backlog:
                yield f"id: {e['seq']}\nevent: {e['type']}\ndata: {json.dumps(e, default=str)}\n\n".encode()
            if finished:
                yield b"event: end\ndata: {}\n\n"
                return
            while True:
                try:
                    e = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield b": keep-alive\n\n"
                    continue
                if e is None:
                    yield b"event: end\ndata: {}\n\n"
                    return
                yield f"id: {e['seq']}\nevent: {e['type']}\ndata: {json.dumps(e, default=str)}\n\n".encode()
        finally:
            if queue in run.subscribers:
                run.subscribers.remove(queue)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/runs/{run_id}/events/list")
async def events_list(run_id: str, request: Request, after: int = 0) -> list[dict[str, Any]]:
    return [e for e in _own(run_id, request).events if e["seq"] > after]


class Answer(BaseModel):
    answer: str = Field(max_length=200)


@app.post("/runs/{run_id}/answer")
async def answer(run_id: str, body: Answer, request: Request) -> dict[str, str]:
    run = _own(run_id, request)
    if run.pending is None or run.pending.kind != "question":
        raise HTTPException(409, "this run is not waiting for an answer")
    run.pending.future.set_result(body.answer)
    return {"status": "resumed"}


class Approve(BaseModel):
    approve: bool


@app.post("/runs/{run_id}/approve")
async def approve(run_id: str, body: Approve, request: Request) -> dict[str, str]:
    run = _own(run_id, request)
    if run.pending is None or run.pending.kind != "approval":
        raise HTTPException(409, "this run is not waiting for an approval")
    run.pending.future.set_result(body.approve)
    return {"status": "approved" if body.approve else "declined"}


@app.post("/runs/{run_id}/replay", status_code=202)
async def replay(run_id: str, request: Request) -> dict[str, Any]:
    """Re-run a stored run with the tool results recorded in its trace (no model, no network)."""
    user = _user(request)
    trace = await ServiceClient("agentops", timeout=30).get(f"/runs/{run_id}/trace")
    recorded: dict[str, list[Any]] = {}
    for rec in trace["records"]:
        if rec.get("service") == "orchestrator" and rec.get("kind") == "tool_call" and rec.get("error") is None:
            output = rec.get("output")
            if isinstance(output, str):
                try:
                    output = json.loads(output)
                except ValueError:
                    continue
            recorded.setdefault(rec["tool"], []).append(output)
    meta = trace.get("meta") or {}
    kind, body = meta.get("kind"), meta.get("input")
    if kind not in WORKFLOWS or body is None:
        raise HTTPException(422, "the stored trace has no workflow input to replay")
    run = _start(kind, user, body, replay=recorded)
    return {"run_id": run.id, "replay_of": run_id, "recorded_calls": sum(len(v) for v in recorded.values())}


class ChallengeBody(BaseModel):
    version: int
    dimension: str
    claim: str | None = Field(default=None, max_length=2000)
    evidence_ids: list[str] | None = None


@app.post("/ideas/{idea_id}/challenge")
async def challenge(idea_id: str, body: ChallengeBody, request: Request) -> dict[str, Any]:
    """U8: the critic re-checks a claim against its evidence and defends or removes it."""
    user = _user(request)
    profile_svc = ServiceClient("profile", timeout=30)
    token = run_id_var.set(f"challenge_{idea_id}_{body.version}")
    try:
        current = await profile_svc.get(f"/ideas/{idea_id}/versions/{body.version}")
        verdict = current.get("verdict")
        if not verdict:
            raise HTTPException(404, "no verdict for this version")
        score = next((s for s in verdict["scores"] if s["dimension"] == body.dimension), None)
        if score is None:
            raise HTTPException(404, "no score for that dimension")
        claim = {"claim_id": f"{body.dimension}-claim", "text": body.claim or score["reason"],
                 "evidence_ids": body.evidence_ids or score["evidence_ids"], "dimension": body.dimension}
        async with tracer.step("decision", agent="critic", tool="challenge", input=claim) as step:
            check = (await ServiceClient("critic", timeout=30).post("/check", json={"claims": [claim]}))[0]
            step.output = check
        if check["supported"]:
            return {"outcome": "defended", "check": check, "verdict": verdict}
        objection = {"objection_id": f"user-{body.dimension}", "dimension": body.dimension, "text": claim["text"],
                     "evidence_ids": claim["evidence_ids"], "severity": "major", "accepted": True}
        engine = ServiceClient("verdict", timeout=30)
        scores = await engine.post("/challenge/apply", json={"scores": verdict["scores"], "objections": [objection]})
        for s in scores:
            if s["dimension"] == body.dimension:
                s["evidence_ids"] = [i for i in s["evidence_ids"] if i in check["supporting_ids"]]
                s["reason"] = f"Claim removed after challenge: {check['reason']}"
                if not s["evidence_ids"]:
                    s["abstained"], s["score"] = True, None
        new = await engine.post("/verdict", json={
            "idea_id": idea_id, "version": body.version, "run_id": verdict.get("run_id"), "scores": scores,
            "profile": verdict.get("profile") or {"user_id": user}, "gate_inputs": verdict.get("gate_inputs") or {}})
        card = {**(verdict.get("card") or {}), "challenge": {"dimension": body.dimension, "check": check}}
        await profile_svc.post("/verdicts", json={"idea_id": idea_id, "version": body.version, "verdict": new,
                                                  "stage": "challenge", "card": {**card, "verdict": new}})
        return {"outcome": "removed", "check": check, "verdict": new,
                "before": {"verdict": verdict["verdict"], "score": verdict["score"]}}
    except ServiceError as exc:
        raise HTTPException(exc.status if exc.status < 500 else 502, str(exc.detail)) from exc
    finally:
        run_id_var.reset(token)
        await SINK.drain()


@app.get("/compare")
async def compare(a: str, b: str, request: Request) -> dict[str, Any]:
    _user(request)
    profile_svc = ServiceClient("profile", timeout=30)
    out = {}
    for key, idea_id in (("a", a), ("b", b)):
        idea = await profile_svc.get(f"/ideas/{idea_id}")
        latest = next((v for v in reversed(idea["versions"]) if v.get("verdict")), None)
        if latest is None:
            raise HTTPException(404, f"idea {idea_id} has no verdict yet")
        v = latest["verdict"]
        out[key] = {"idea_id": idea_id, "title": idea["title"], "version": latest["version"], "verdict": v["verdict"],
                    "stability": v["stability"], "score": v["score"], "confidence": v["confidence"],
                    "dimensions": {s["dimension"]: {"score": s["score"], "confidence": s["confidence"],
                                                    "evidence_ids": s["evidence_ids"]} for s in v["scores"]}}
    dims = ["demand_pain", "competition", "differentiation", "feasibility", "risk", "learning"]
    out["diff"] = {d: _diff(out["a"]["dimensions"].get(d, {}).get("score"), out["b"]["dimensions"].get(d, {}).get("score"))
                   for d in dims}
    return out


def _diff(x: float | None, y: float | None) -> float | None:
    return None if x is None or y is None else round(x - y, 2)
