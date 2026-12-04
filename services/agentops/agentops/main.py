"""M13 AgenticOps service.

POST /trace                 write trace records (batched by every module)
GET  /runs, /runs/{id}/trace   run summaries and full traces;  PUT /runs/{id}/meta  workflow input for replay
GET  /registry              prompts, rubrics and configs with versions and hashes
GET  /budgets               the caps enforced by M3 and M5
POST /drift/run, GET /drift/latest   drift reports (after each ingestion)
GET  /eval/latest           latest evaluation-harness and fine-tuning results
GET  /dashboard, /dashboard/data     the operations dashboard
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from ideagate_common import settings
from ideagate_common.app import create_app
from ideagate_common.configfiles import load_yaml, registry
from ideagate_common.http import ServiceClient, ServiceError, is_configured
from ideagate_common.metrics import REGISTRY
from ideagate_common.schemas import TraceRecord

from . import drift
from .store import TraceStore

app = create_app("agentops", title="M13 AgenticOps")
STORE: TraceStore | None = None
RECORDS = REGISTRY.counter("ideagate_agentops_records_total", "Trace records stored")
SCRAPE = ["gateway", "orchestrator", "kb", "scorer", "critic", "tools", "profile", "validators", "ideation", "verdict"]


def store() -> TraceStore:
    global STORE
    if STORE is None:
        STORE = TraceStore()
    return STORE


def results_dir() -> Path:
    return Path(settings.env("EVAL_RESULTS_DIR", "/data/eval-results") or "/data/eval-results")


@app.post("/trace")
async def trace(records: list[TraceRecord]) -> dict[str, int]:
    n = store().append([r.model_dump(mode="json") for r in records])
    RECORDS.inc(n)
    return {"stored": n}


class Meta(BaseModel):
    kind: str
    input: dict[str, Any]
    user_id: str = ""


@app.put("/runs/{run_id}/meta")
async def put_meta(run_id: str, meta: Meta) -> dict[str, str]:
    store().set_meta(run_id, meta.model_dump())
    return {"status": "ok"}


@app.get("/runs")
async def runs(limit: int = 50) -> list[dict[str, Any]]:
    s = store()
    out = [x for rid in s.summaries if (x := s.summary(rid))]
    out.sort(key=lambda r: str(r["last_ts"]), reverse=True)
    return out[:limit]


@app.get("/runs/{run_id}/trace")
async def run_trace(run_id: str) -> dict[str, Any]:
    s = store()
    records = s.records(run_id)
    if not records:
        raise HTTPException(404, "no trace for this run")
    records.sort(key=lambda r: str(r.get("ts")))
    return {"run_id": run_id, "meta": s.meta(run_id), "summary": s.summary(run_id), "records": records}


@app.get("/registry")
async def get_registry() -> dict[str, Any]:
    return registry()


@app.get("/budgets")
async def budgets() -> dict[str, Any]:
    return load_yaml("budgets.yaml")


class DriftRequest(BaseModel):
    freshness: dict[str, Any] | None = None
    window_days: int = Field(default=7, ge=1, le=90)


@app.post("/drift/run")
async def drift_run(req: DriftRequest) -> dict[str, Any]:
    freshness = req.freshness
    if freshness is None:
        freshness = await ServiceClient("kb", timeout=60).get("/stats")
    (cur_from, cur_to), (prev_from, prev_to) = drift.windows(req.window_days)
    profile = ServiceClient("profile", timeout=30)
    try:
        current = await profile.get("/verdicts/stats", params={"since": cur_from.isoformat(), "until": cur_to.isoformat()})
        previous = await profile.get("/verdicts/stats", params={"since": prev_from.isoformat(), "until": prev_to.isoformat()})
    except ServiceError:
        current, previous = {}, {}
    report = drift.build_report(freshness, current, previous, drift.latest(results_dir()), req.window_days)
    path = drift.save(report, results_dir())
    report["file"] = path.name
    return report


@app.get("/drift/latest")
async def drift_latest() -> dict[str, Any]:
    report = drift.latest(results_dir())
    if report is None:
        raise HTTPException(404, "no drift report yet")
    return report


@app.get("/eval/latest")
async def eval_latest() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in ("evaluation_latest.json", "retrieval_latest.json", "finetune_comparison.json", "tuning.json"):
        path = results_dir() / name
        if path.exists():
            out[name.removesuffix(".json")] = json.loads(path.read_text(encoding="utf-8"))
    return out


async def _scrape(service: str) -> dict[str, Any]:
    if not is_configured(service):
        return {}
    try:
        return await ServiceClient(service, timeout=3, retries=0).get("/metrics", params={"format": "json"})
    except ServiceError:
        return {}


def _sum(snap: dict[str, Any], name: str, **match: str) -> float:
    total = 0.0
    for row in snap.get(name, []):
        if all(row["labels"].get(k) == v for k, v in match.items()):
            total += float(row.get("value", row.get("count", 0)))
    return total


@app.get("/dashboard/data")
async def dashboard_data() -> dict[str, Any]:
    s = store()
    summaries = [x for rid in s.summaries if (x := s.summary(rid)) and not rid.startswith("challenge_")]
    summaries.sort(key=lambda r: str(r["last_ts"]))
    snaps = dict(zip(SCRAPE, await asyncio.gather(*[_scrape(n) for n in SCRAPE]), strict=True))
    agents: dict[str, dict[str, float]] = {}
    for summ in summaries:
        for name, a in summ["agents"].items():
            agg = agents.setdefault(name, {"steps": 0, "latency_ms": 0.0, "cost_usd": 0.0})
            agg["steps"] += a["steps"]
            agg["latency_ms"] += a["latency_ms"]
            agg["cost_usd"] += a["cost_usd"]
    per_agent = sorted(({"agent": k, "steps": v["steps"], "mean_latency_ms": round(v["latency_ms"] / max(v["steps"], 1), 1),
                         "cost_usd": round(v["cost_usd"], 6)} for k, v in agents.items()),
                       key=lambda r: -r["mean_latency_ms"])
    verdict_runs = [x for x in summaries if x.get("kind") in {"validate", "discover", "whatif"}]
    hits = sum(_sum(snaps[n], "ideagate_cache_requests_total", result="hit") for n in ("kb", "profile"))
    misses = sum(_sum(snaps[n], "ideagate_cache_requests_total", result="miss") for n in ("kb", "profile"))
    return {
        "runs": [{"run_id": x["run_id"], "kind": x.get("kind"), "cost_usd": x["cost_usd"], "steps": x["steps"],
                  "errors": x["errors"], "ts": x["last_ts"]} for x in summaries[-40:]],
        "cost_per_verdict": round(sum(x["cost_usd"] for x in verdict_runs) / max(len(verdict_runs), 1), 6),
        "per_agent": per_agent[:16],
        "cache": {"hits": hits, "misses": misses, "hit_rate": round(hits / (hits + misses), 3) if hits + misses else 0.0},
        "fallbacks": _sum(snaps["scorer"], "ideagate_scorer_fallbacks_total"),
        "approvals": {"approved": _sum(snaps["orchestrator"], "ideagate_approvals_total", decision="approved"),
                      "declined": _sum(snaps["orchestrator"], "ideagate_approvals_total", decision="declined")},
        "blocked_injections": _sum(snaps["tools"], "ideagate_blocked_injections_total")
        + _sum(snaps["critic"], "ideagate_blocked_injections_total"),
        "verdicts": {row["labels"].get("verdict"): row["value"]
                     for row in snaps["verdict"].get("ideagate_verdicts_total", [])},
        "drift": drift.latest(results_dir()),
        "evaluation": (await eval_latest()),
    }


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard() -> str:
    return (Path(__file__).parent / "dashboard.html").read_text(encoding="utf-8")
