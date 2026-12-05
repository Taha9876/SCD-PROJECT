"""End-to-end: every module in one process, real workflows, no model, no network."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from evaluation import inprocess

FIXTURE = Path(__file__).resolve().parents[3] / "eval" / "behaviour" / "fixtures" / "mini_raw.jsonl"
INVOICE_IDEA = {
    "title": "Offline invoice tracker for freelancers",
    "one_liner": "Track invoices and late payments offline, with automatic payment reminders",
    "problem": "Freelancers lose track of unpaid invoices and chase late payments by hand",
    "customer": "freelancers",
    "core_features": ["Offline invoice list", "Automatic payment reminders", "CSV export"],
}


@pytest.fixture()
async def system(tmp_path):
    started = await inprocess.start(tmp_path, FIXTURE, k=4)
    profile = httpx.AsyncClient(transport=httpx.ASGITransport(app=started["apps"]["profile"]), base_url="http://p")
    user = (await profile.post("/users/register", json={"email": "e2e@example.com", "password": "long-password"})).json()["user_id"]
    prof = (await profile.get(f"/profiles/{user}")).json()
    prof.update(skills=["python", "react"], hours_per_week=10, weeks_available=12, team_size=2, goal="portfolio",
                learning_goals=["devops"], interests=["fintech", "education"])
    await profile.put(f"/profiles/{user}", json=prof)
    orch = httpx.AsyncClient(transport=httpx.ASGITransport(app=started["apps"]["orchestrator"]), base_url="http://o",
                             headers={"X-User-Id": user}, timeout=60)
    yield {"user": user, "orch": orch, "profile": profile, **started}
    await orch.aclose()
    await profile.aclose()
    inprocess.stop()


async def drive(orch: httpx.AsyncClient, run_id: str, *, approve: bool = True, answers: dict | None = None,
                seen: list | None = None) -> dict:
    for _ in range(600):
        run = (await orch.get(f"/runs/{run_id}")).json()
        pending = run.get("pending")
        if pending and pending["kind"] == "question":
            if seen is not None:
                seen.append(pending)
            value = (answers or {}).get(pending["key"], pending["options"][0]["value"])
            assert (await orch.post(f"/runs/{run_id}/answer", json={"answer": value})).status_code == 200
        elif pending and pending["kind"] == "approval":
            if seen is not None:
                seen.append(pending)
            await orch.post(f"/runs/{run_id}/approve", json={"approve": approve})
        elif run["status"] in {"done", "failed"} and run["state"] == "finished":
            return run
        await asyncio.sleep(0.05)
    raise AssertionError("run did not finish")


async def test_validate_runs_all_states_and_stores_a_verdict(system):
    orch = system["orch"]
    run_id = (await orch.post("/runs/validate", json={"idea": INVOICE_IDEA, "deep_search": False})).json()["run_id"]
    seen: list = []
    run = await drive(orch, run_id, seen=seen)
    assert run["status"] == "done", run["error"]
    card = run["result"]
    verdict = card["verdict"]
    assert verdict["verdict"] in {"GO", "PIVOT", "NO-GO", "INSUFFICIENT_EVIDENCE"}
    assert {s["dimension"] for s in verdict["scores"]} == {
        "demand_pain", "competition", "differentiation", "feasibility", "risk", "learning"}
    for s in verdict["scores"]:
        assert s["abstained"] or s["evidence_ids"], s  # every score cites evidence or abstains
        assert s["rubric_version"].endswith("@v1")
    assert set(verdict["gates"]) == {"evidence", "feasibility", "risk", "duplicate"}
    # every question asked must have been able to change the verdict
    for q in [p for p in seen if p["kind"] == "question"]:
        assert len({o["leads_to"] for o in q["options"]}) > 1
    events = (await orch.get(f"/runs/{run_id}/events/list")).json()
    states = [e["state"] for e in events if e["type"] == "state"]
    for expected in ("intake", "evidence", "scorers", "features", "verdict", "challenge", "stability", "card"):
        assert expected in states
    stored = (await system["profile"].get(f"/ideas/{card['idea_id']}")).json()
    assert stored["versions"][0]["verdict"]["verdict"] == verdict["verdict"]
    from ideagate_common.tracing import SINK

    await SINK.drain()
    trace = await httpx.AsyncClient(transport=httpx.ASGITransport(app=system["apps"]["agentops"]),
                                    base_url="http://a").get(f"/runs/{run_id}/trace")
    records = trace.json()["records"]
    assert any(r["kind"] == "decision" for r in records)
    assert any(r["service"] == "scorer" for r in records)  # traces from other modules join the same run


async def test_same_idea_and_profile_hits_the_verdict_cache(system):
    orch = system["orch"]
    first = await drive(orch, (await orch.post("/runs/validate", json={"idea": INVOICE_IDEA, "ask_questions": False,
                                                                        "deep_search": False})).json()["run_id"])
    second = await drive(orch, (await orch.post("/runs/validate", json={"idea": INVOICE_IDEA, "ask_questions": False,
                                                                         "deep_search": False})).json()["run_id"])
    assert first["result"]["cache_hit"] is False
    assert second["result"]["cache_hit"] is True
    assert second["result"]["verdict"]["verdict"] == first["result"]["verdict"]["verdict"]


async def test_thin_evidence_asks_before_deep_search_and_respects_decline(system):
    orch = system["orch"]
    idea = {"title": "Beekeeping hive sound analyser", "one_liner": "Listens to beehives and detects swarming early",
            "customer": "hobby beekeepers"}
    seen: list = []
    run = await drive(orch, (await orch.post("/runs/validate", json={"idea": idea})).json()["run_id"],
                      approve=False, seen=seen)
    approvals = [p for p in seen if p["kind"] == "approval"]
    assert approvals and approvals[0]["estimate_usd"] > 0 and "budget" in approvals[0]["reason"]
    assert run["status"] == "done"
    assert run["result"]["evidence_search"]["deep_search"] == "declined"
    assert run["result"]["verdict"]["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert run["result"]["verdict"]["missing"]  # the card says what was missing


async def test_discover_proposes_validated_ideas_that_cite_gaps(system):
    orch = system["orch"]
    run = await drive(orch, (await orch.post("/runs/discover", json={"wish": "tools for freelancers and students",
                                                                     "n": 2})).json()["run_id"])
    assert run["status"] == "done", run["error"]
    ranked = run["result"]["ranked"]
    assert ranked, run["result"]
    for item in ranked:
        assert item["verdict"] in {"GO", "PIVOT", "NO-GO", "INSUFFICIENT_EVIDENCE"}
        assert item["gap_evidence_ids"]
    events = (await orch.get(f"/runs/{run['run_id']}/events/list")).json()
    assert {"niches", "ideator", "gap_analyst", "skeptic", "critic", "validate", "result"} <= {
        e["state"] for e in events if e["type"] == "state"}


async def test_challenge_removes_an_unsupported_claim_and_whatif_creates_version_two(system):
    orch = system["orch"]
    run = await drive(orch, (await orch.post("/runs/validate", json={"idea": INVOICE_IDEA, "ask_questions": False,
                                                                      "deep_search": False})).json()["run_id"])
    card = run["result"]
    idea_id = card["idea_id"]
    dims = {s["dimension"]: s for s in card["verdict"]["scores"]}
    target = next(d for d, s in dims.items() if s["evidence_ids"])
    bad = await orch.post(f"/ideas/{idea_id}/challenge", json={
        "version": 1, "dimension": target, "claim": "Quantum blockchain spaceships dominate this market"})
    assert bad.status_code == 200, bad.text
    assert bad.json()["outcome"] == "removed"
    if card["proposals"]:
        proposal = card["proposals"][0]
        r2 = await drive(orch, (await orch.post("/runs/whatif", json={"idea_id": idea_id, "version": 1,
                                                                      "proposal": proposal})).json()["run_id"])
        assert r2["status"] == "done", r2["error"]
        assert r2["result"]["version"] == 2
        assert r2["result"]["whatif"]["change"] == proposal["change"]
        versions = (await system["profile"].get(f"/ideas/{idea_id}")).json()["versions"]
        assert [v["version"] for v in versions] == [1, 2]


async def test_compare_two_ideas_on_all_six_dimensions(system):
    orch = system["orch"]
    a = await drive(orch, (await orch.post("/runs/validate", json={"idea": INVOICE_IDEA, "ask_questions": False,
                                                                    "deep_search": False})).json()["run_id"])
    b = await drive(orch, (await orch.post("/runs/validate", json={"idea": {
        "title": "Exam timetable clash checker", "one_liner": "Detects exam timetable clashes and plans revision",
        "customer": "students"}, "ask_questions": False, "deep_search": False})).json()["run_id"])
    cmp = (await orch.get("/compare", params={"a": a["result"]["idea_id"], "b": b["result"]["idea_id"]})).json()
    assert set(cmp["diff"]) == {"demand_pain", "competition", "differentiation", "feasibility", "risk", "learning"}
