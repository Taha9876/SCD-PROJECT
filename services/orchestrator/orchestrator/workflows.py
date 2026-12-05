"""Discover and Validate workflows (description Figures 2 and 3).

The language model only produces evidence-backed scores, ideas and
objections. Every verdict comes from M11.
"""

from __future__ import annotations

import asyncio
from typing import Any

from ideagate_common.configfiles import load_yaml
from ideagate_common.http import ServiceError
from ideagate_common.relevance import relevance_floor
from ideagate_common.schemas import Idea, StudentProfile
from ideagate_common.text import content_words

from .runtime import Ctx, Declined, StateMachine

VALIDATE_STATES = ["intake", "evidence", "scorers", "features", "clarify", "verdict", "challenge", "stability", "card"]
DISCOVER_STATES = ["request", "niches", "ideator", "gap_analyst", "skeptic", "critic", "validate", "result"]
SCORER_OF = {"demand_pain": "demand", "competition": "competition", "differentiation": "competition",
             "feasibility": "feasibility", "learning": "feasibility", "risk": "risk"}
RANK = {"GO": 0, "PIVOT": 1, "NO-GO": 2, "INSUFFICIENT_EVIDENCE": 3}


class Sub:
    """Lets validate run inside Discover: sub-states become events instead of run states."""

    def __init__(self, ctx: Ctx, sm: StateMachine | None, label: str) -> None:
        self.ctx, self.sm, self.label = ctx, sm, label

    def enter(self, state: str) -> None:
        if self.sm is not None:
            self.sm.enter(state)
        else:
            self.ctx.emit("substate", idea=self.label, state=state)


async def versions(ctx: Ctx) -> dict[str, str]:
    cfg = await ctx.call("verdict", "GET", "/config", agent="supervisor", retries=1)
    kb = await ctx.call("kb", "GET", "/version", agent="supervisor", retries=1)
    return {"rubrics": cfg["rubric_set"], "engine": f"{cfg['engine_version']}:{cfg['config_hash']}",
            "index": kb["index_version"]}


def keywords(idea: Idea, limit: int = 6) -> str:
    words = sorted(content_words(f"{idea.title} {idea.one_liner} {idea.problem}"), key=len, reverse=True)
    return " ".join(words[:limit])


async def gather_evidence(ctx: Ctx, idea: Idea, allow_deep_search: bool) -> dict[str, Any]:
    """Step 2: retrieve cards; scout on demand (with approval) when the evidence is thin."""
    found = await ctx.call("kb", "POST", "/search", {"query": idea.as_text()[:900], "top_k": 12},
                           agent="evidence")
    floor = relevance_floor(found.get("reranker", ""))
    relevant = [i for i in found["items"] if i["score"] >= floor]
    cards = {i["card_id"] for i in relevant}
    platforms = {i["source"] for i in relevant}
    thin = len(cards) < 6 or len(platforms) < 2
    info: dict[str, Any] = {"cards": len(cards), "platforms": sorted(platforms), "deep_search": "not needed"}
    if not thin:
        return info
    if not allow_deep_search:
        info["deep_search"] = "skipped"
        return info
    deep = load_yaml("budgets.yaml")["deep_search"]
    pricing = load_yaml("budgets.yaml")["pricing"]
    est = deep["pages"] * deep["page_cost_usd"] + deep["est_tokens"] * pricing["default"][0] / 1e6
    approved = await ctx.approve_spend(
        "deep_search", est,
        f"Only {len(cards)} relevant card(s) on {len(platforms)} platform(s). A live search on HN, GitHub and the YC "
        f"directory would fetch about {deep['pages']} pages.")
    if not approved:
        info["deep_search"] = "declined"
        return info
    ctx.run.budget.charge(usd=deep["pages"] * deep["page_cost_usd"], pages=deep["pages"], steps=0)
    try:
        res = await ctx.call("scouts", "POST", "/search", {"query": keywords(idea), "max_pages": deep["pages"]},
                             agent="scout_on_demand", timeout=240, retries=0)
        info["deep_search"] = {"pages": res.get("pages"), "sources": res.get("sources"),
                               "added": (res.get("ingested") or {}).get("added", 0)}
    except ServiceError as exc:  # a failed scout is a degraded run, not a failed one
        info["deep_search"] = f"failed: {exc.detail}"
    return info


def merge_scores(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_dim = {s["dimension"]: s for s in old}
    for s in new:
        by_dim[s["dimension"]] = s
    order = ["demand_pain", "competition", "differentiation", "feasibility", "risk", "learning"]
    return [by_dim[d] for d in order if d in by_dim]


async def run_scorers(ctx: Ctx, idea: Idea, profile: StudentProfile, scorers: list[str] | None = None,
                      engine_only: bool = False) -> dict[str, Any]:
    body = {"idea": idea.model_dump(mode="json"), "profile": profile.model_dump(mode="json"),
            "scorers": scorers, "engine_only": engine_only}

    async def go() -> dict[str, Any]:
        return await ctx.call("validators", "POST", "/scores", body, agent="validators", timeout=180)

    return await ctx.cached("scorers", body, go)


def market_evidence(scores: list[dict[str, Any]]) -> list[str]:
    """Evidence that counts for the Evidence gate: what shows the problem and the market.

    Demand citations always count; competitor and gap citations count only when
    real competitors or gaps were found. "Comparable builds" (feasibility,
    learning) and risk citations describe other things, so they never count.
    """
    ids: list[str] = []
    for s in scores:
        feats = s.get("features") or {}
        dim = s["dimension"]
        if (dim == "demand_pain" or (dim == "competition" and feats.get("n_competitors", 0) > 0)
                or (dim == "differentiation" and feats.get("gap_matches", 0) > 0)):
            ids += s.get("evidence_ids", [])
    return list(dict.fromkeys(ids))


async def gate_features(ctx: Ctx, idea: Idea, profile: StudentProfile, scored: dict[str, Any]) -> dict[str, Any]:
    ids = market_evidence(scored["scores"])
    hints = scored.get("gate_hints", {})
    return await ctx.call("analyst", "POST", "/gate-features", {
        "idea": idea.model_dump(mode="json"), "profile": profile.model_dump(mode="json"), "evidence_ids": ids,
        "est_effort_hours": hints.get("est_effort_hours", 0.0), "risk_blockers": hints.get("risk_blockers", []),
    }, agent="features")


def verdict_body(idea_id: str | None, version: int, ctx: Ctx, scores: list[dict[str, Any]],
                 profile: StudentProfile, gate_inputs: dict[str, Any]) -> dict[str, Any]:
    return {"idea_id": idea_id, "version": version, "run_id": ctx.run.id, "scores": scores,
            "profile": profile.model_dump(mode="json"), "gate_inputs": gate_inputs}


async def clarify(ctx: Ctx, sub: Sub, idea: Idea, profile: StudentProfile, scored: dict[str, Any],
                  gates: dict[str, Any], idea_id: str | None, version: int) -> tuple[Idea, dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """U5: ask only the questions whose possible answers lead to different verdicts."""
    cfg = load_yaml("clarify.yaml")
    asked: list[dict[str, Any]] = []
    text = idea.as_text().lower()
    for q in cfg["questions"]:
        if len(asked) >= int(cfg.get("max_questions", 2)):
            break
        if q["key"] in idea.assumptions or any(s in text for s in q.get("skip_if_text", [])):
            continue
        scorers = sorted({SCORER_OF[d] for d in q["affects"]})
        variants = []
        for opt in q["options"]:
            variant = idea.model_copy(update={"assumptions": {**idea.assumptions, q["key"]: str(opt["value"])}})
            preview = await run_scorers(ctx, variant, profile, scorers, engine_only=True)
            scores = merge_scores(scored["scores"], preview["scores"])
            gi = dict(gates["gate_inputs"])
            if "est_effort_hours" in preview.get("gate_hints", {}):
                gi["est_effort_hours"] = preview["gate_hints"]["est_effort_hours"]
            if "risk_blockers" in preview.get("gate_hints", {}):
                gi["risk_blockers"] = preview["gate_hints"]["risk_blockers"]
            variants.append(verdict_body(idea_id, version, ctx, scores, profile, gi))
        results = (await ctx.call("verdict", "POST", "/preview", {"variants": variants}, agent="clarify"))["results"]
        labels = {r["verdict"] for r in results}
        ctx.decision("question_value", {"question": q["key"], "verdicts": [r["verdict"] for r in results],
                                        "ask": len(labels) > 1})
        if len(labels) <= 1:
            continue  # the answer would not change the result: do not ask
        sub.enter("clarify")
        options = [{**o, "leads_to": r["verdict"]} for o, r in zip(q["options"], results, strict=True)]
        answer = await ctx.ask("question", {"key": q["key"], "question": q["text"], "options": options,
                                            "idea": idea.title})
        value = str(answer if answer is not None else q["options"][0]["value"])
        if value not in {str(o["value"]) for o in q["options"]}:
            value = str(q["options"][0]["value"])
        idea = idea.model_copy(update={"assumptions": {**idea.assumptions, q["key"]: value}})
        asked.append({"key": q["key"], "question": q["text"], "answer": value})
        if idea_id:
            await ctx.safe_call("profile", "POST", f"/conversations/{idea_id}/turns",
                                {"role": "user", "text": f"{q['text']} -> {value}"}, agent="supervisor")
        # re-run only the scorers this answer affects
        rescored = await run_scorers(ctx, idea, profile, scorers)
        scored = {**scored, "scores": merge_scores(scored["scores"], rescored["scores"]),
                  "gate_hints": {**scored.get("gate_hints", {}), **rescored.get("gate_hints", {})},
                  "evidence": {**scored.get("evidence", {}), **rescored.get("evidence", {})}}
        gates = await gate_features(ctx, idea, profile, scored)
    return idea, scored, gates, asked


async def validate_core(ctx: Ctx, idea: Idea, profile: StudentProfile, *, idea_id: str | None, version: int,
                        sm: StateMachine | None = None, allow_questions: bool = True,
                        allow_deep_search: bool = True, use_cache: bool = True, label: str = "") -> dict[str, Any]:
    sub = Sub(ctx, sm, label or idea.title)
    sub.enter("intake")
    vers = await versions(ctx)
    cache_idea = idea.model_dump(mode="json", exclude={"id", "version"})
    if use_cache and idea_id:
        hit = await ctx.call("profile", "POST", "/cache/verdict/lookup", {
            "user_id": ctx.run.user_id, "idea": cache_idea, "profile_version": profile.version,
            "rubric_version": vers["rubrics"], "engine_version": vers["engine"], "index_version": vers["index"],
        }, agent="cache")
        ctx.emit("cache", step="verdict", hit=hit["hit"])
        if hit["hit"]:
            card = {**hit["verdict"], "idea_id": idea_id, "version": version, "cache_hit": True}
            card["verdict"] = {**card["verdict"], "idea_id": idea_id, "version": version, "run_id": ctx.run.id}
            sub.enter("card")
            await ctx.call("profile", "POST", "/verdicts", {"idea_id": idea_id, "version": version,
                                                            "verdict": card["verdict"], "card": card}, agent="supervisor")
            return card

    sub.enter("evidence")
    evidence_info = await gather_evidence(ctx, idea, allow_deep_search)

    sub.enter("scorers")
    scored = await run_scorers(ctx, idea, profile)

    sub.enter("features")
    gates = await gate_features(ctx, idea, profile, scored)

    asked: list[dict[str, Any]] = []
    if allow_questions:
        idea, scored, gates, asked = await clarify(ctx, sub, idea, profile, scored, gates, idea_id, version)

    sub.enter("verdict")
    body = verdict_body(idea_id, version, ctx, scored["scores"], profile, gates["gate_inputs"])
    initial = await ctx.call("verdict", "POST", "/verdict", body, agent="verdict_engine")
    ctx.decision("initial_verdict", {"verdict": initial["verdict"], "score": initial["score"]})

    sub.enter("challenge")
    objections: list[dict[str, Any]] = []
    scores = scored["scores"]
    if initial["score"] is not None:
        raw = await ctx.call("ideation", "POST", "/skeptic/scores", {
            "idea": idea.model_dump(mode="json"), "scores": scores, "evidence": scored.get("evidence", {}),
            "nearest_products": scored.get("nearest_products", [])}, agent="skeptic")
        if raw:
            objections = await ctx.call("critic", "POST", "/objections/review", {"objections": raw}, agent="critic")
            accepted = [o for o in objections if o.get("accepted")]
            ctx.decision("objections", {"raised": len(objections), "accepted": len(accepted)})
            if accepted:
                scores = await ctx.call("verdict", "POST", "/challenge/apply",
                                        {"scores": scores, "objections": accepted}, agent="verdict_engine")

    sub.enter("stability")
    final = await ctx.call("verdict", "POST", "/verdict",
                           verdict_body(idea_id, version, ctx, scores, profile, gates["gate_inputs"]),
                           agent="verdict_engine")
    proposals: list[dict[str, Any]] = []
    if final.get("what_would_make_go"):
        changes = [c for c in final["what_would_make_go"] if c.get("dimension")]
        if changes:
            props = await ctx.call("ideation", "POST", "/whatif/proposals", {
                "idea": idea.model_dump(mode="json"), "profile": profile.model_dump(mode="json"), "changes": changes,
                "context": {"gaps": scored.get("gaps", []), "nearest_products": scored.get("nearest_products", []),
                            "niche": scored.get("niche")}}, agent="whatif")
            proposals = props["proposals"]

    sub.enter("card")
    card = {
        "idea_id": idea_id, "version": version, "idea": idea.model_dump(mode="json"), "verdict": final,
        "initial": {"verdict": initial["verdict"], "score": initial["score"]},
        "objections": objections, "proposals": proposals, "questions": asked,
        "evidence": {d: items[:6] for d, items in scored.get("evidence", {}).items()},
        "gate_details": {k: v for k, v in gates.items() if k != "gate_inputs"},
        "niche": scored.get("niche"), "gaps": scored.get("gaps", []),
        "nearest_products": scored.get("nearest_products", [])[:5],
        "evidence_search": evidence_info, "versions": vers, "cache_hit": False,
    }
    if idea_id:
        await ctx.call("profile", "POST", "/verdicts", {"idea_id": idea_id, "version": version, "verdict": final,
                                                        "card": card}, agent="supervisor")
        await ctx.safe_call("profile", "POST", "/cache/verdict/store", {
            "user_id": ctx.run.user_id, "idea": cache_idea, "profile_version": profile.version,
            "rubric_version": vers["rubrics"], "engine_version": vers["engine"], "index_version": vers["index"],
            "verdict": card}, agent="cache")
    return card


async def load_profile(ctx: Ctx, override: dict[str, Any] | None) -> StudentProfile:
    if override:
        return StudentProfile(**override)
    body = await ctx.call("profile", "GET", f"/profiles/{ctx.run.user_id}", agent="supervisor")
    return StudentProfile(**body)


async def validate_workflow(ctx: Ctx) -> dict[str, Any]:
    sm = StateMachine(ctx, "validate", VALIDATE_STATES)
    inp = ctx.run.input
    profile = await load_profile(ctx, inp.get("profile"))
    idea = Idea(**inp["idea"])
    rail = await ctx.call("critic", "POST", "/rail/input", {"text": idea.as_text(), "kind": "idea"}, agent="input_rail")
    if not rail["allowed"]:
        ctx.decision("input_rejected", rail)
        raise Declined("the idea text was rejected by the input rail: " + "; ".join(rail["issues"]))
    idea_id, version = inp.get("idea_id"), int(inp.get("version") or 1)
    if not idea_id:
        created = await ctx.call("profile", "POST", "/ideas", {"user_id": ctx.run.user_id, "idea": idea.model_dump(mode="json"),
                                                               "note": "submitted for validation"}, agent="supervisor")
        idea_id, version = created["idea_id"], created["version"]
    idea = idea.model_copy(update={"id": idea_id, "version": version})
    return await validate_core(ctx, idea, profile, idea_id=idea_id, version=version, sm=sm,
                               allow_questions=bool(inp.get("ask_questions", True)),
                               allow_deep_search=bool(inp.get("deep_search", True)),
                               use_cache=bool(inp.get("use_cache", True)))


async def whatif_workflow(ctx: Ctx) -> dict[str, Any]:
    """U7: apply a proposed change -> version N+1, re-run the scorers and the engine."""
    sm = StateMachine(ctx, "validate", VALIDATE_STATES)
    inp = ctx.run.input
    idea_id, base_version, proposal = inp["idea_id"], int(inp["version"]), inp["proposal"]
    current = await ctx.call("profile", "GET", f"/ideas/{idea_id}/versions/{base_version}", agent="supervisor")
    idea = Idea(**current["idea"])
    edits = {k: v for k, v in proposal.items() if k in {"title", "one_liner", "problem", "customer", "core_features",
                                                        "assumptions", "gap_evidence_ids"} and v}
    new_idea = idea.model_copy(update=edits)
    created = await ctx.call("profile", "POST", f"/ideas/{idea_id}/versions",
                             {"idea": new_idea.model_dump(mode="json"), "note": proposal.get("change", "what-if")},
                             agent="supervisor")
    version = created["version"]
    new_idea = new_idea.model_copy(update={"id": idea_id, "version": version})
    profile = await load_profile(ctx, None)
    card = await validate_core(ctx, new_idea, profile, idea_id=idea_id, version=version, sm=sm,
                               allow_questions=False, allow_deep_search=False, use_cache=False)
    before = current.get("verdict") or {}
    card["whatif"] = {"from_version": base_version, "change": proposal.get("change"),
                      "expected": proposal.get("target"),
                      "before": {"verdict": before.get("verdict"), "score": before.get("score"),
                                 "stability": before.get("stability")}}
    return card


async def discover_workflow(ctx: Ctx) -> dict[str, Any]:
    sm = StateMachine(ctx, "discover", DISCOVER_STATES)
    inp = ctx.run.input
    target = int(inp.get("n", 3))
    budgets = load_yaml("budgets.yaml")["run"]
    max_rounds = int(budgets.get("max_debate_rounds", 3))

    sm.enter("request")
    profile = await load_profile(ctx, inp.get("profile"))
    wish = (inp.get("wish") or "").strip()
    if wish:
        rail = await ctx.call("critic", "POST", "/rail/input", {"text": wish, "kind": "wish"}, agent="input_rail")
        if not rail["allowed"]:
            raise Declined("the request was rejected by the input rail: " + "; ".join(rail["issues"]))
        wish = rail["text"]

    sm.enter("niches")
    niches = (await ctx.call("analyst", "POST", "/niches/fit", {"profile": profile.model_dump(mode="json"),
                                                                "wish": wish or None, "limit": 4},
                             agent="niche_analyst"))["niches"]
    ctx.decision("niches", [{"name": n["name"], "status": n["status"], "fit": n["fit"]} for n in niches])

    survivors: list[dict[str, Any]] = []
    used_gaps: set[str] = set()
    debate: list[dict[str, Any]] = []
    for round_no in range(1, max_rounds + 1):
        need = target + 1 - len(survivors)
        if need <= 0:
            break
        sm.enter("ideator")
        made = await ctx.call("ideation", "POST", "/ideate", {
            "profile": profile.model_dump(mode="json"), "niches": niches, "n": need + 1,
            "exclude_gaps": sorted(used_gaps), "avoid_titles": [s["idea"]["title"] for s in survivors]},
            agent="ideator", timeout=120)
        ideas = made["ideas"]
        if not ideas:
            ctx.decision("debate_stop", {"round": round_no, "reason": "no new ideas"})
            break
        for i in ideas:
            used_gaps.add(i.get("assumptions", {}).get("gap_id", ""))

        sm.enter("gap_analyst")
        ideas = (await ctx.call("ideation", "POST", "/gap-analyst", {"ideas": ideas}, agent="gap_analyst",
                                timeout=120))["ideas"]

        sm.enter("skeptic")
        objections = (await ctx.call("ideation", "POST", "/skeptic", {"ideas": ideas}, agent="skeptic",
                                     timeout=120))["objections"]

        sm.enter("critic")
        reviewed = await ctx.call("critic", "POST", "/objections/review", {"objections": objections},
                                  agent="critic") if objections else []
        for idea in ideas:
            mine = [o for o in reviewed if o["idea_title"] == idea["title"]]
            fatal = [o for o in mine if o["accepted"] and o["severity"] == "fatal"]
            entry = {"round": round_no, "title": idea["title"], "objections": mine, "dropped": bool(fatal)}
            debate.append(entry)
            if fatal:
                ctx.decision("idea_dropped", {"title": idea["title"], "because": fatal[0]["text"]})
            elif not any(s["idea"]["title"] == idea["title"] for s in survivors):
                survivors.append({"idea": idea, "objections": mine})
        ctx.decision("debate_round", {"round": round_no, "proposed": len(ideas), "survivors": len(survivors)})

    sm.enter("validate")
    chosen = survivors[: target + 1]

    async def one(entry: dict[str, Any]) -> dict[str, Any]:
        idea = Idea(**entry["idea"])
        created = await ctx.call("profile", "POST", "/ideas", {"user_id": ctx.run.user_id,
                                                               "idea": idea.model_dump(mode="json"),
                                                               "note": "generated by Discover"}, agent="supervisor")
        idea = idea.model_copy(update={"id": created["idea_id"], "version": 1})
        card = await validate_core(ctx, idea, profile, idea_id=created["idea_id"], version=1, sm=None,
                                   allow_questions=False, allow_deep_search=False, use_cache=False, label=idea.title)
        card["debate"] = entry["objections"]
        return card

    cards = await asyncio.gather(*[one(e) for e in chosen], return_exceptions=True)
    ok_cards = [c for c in cards if isinstance(c, dict)]
    failures = [str(c) for c in cards if not isinstance(c, dict)]

    sm.enter("result")
    ok_cards.sort(key=lambda c: (RANK.get(c["verdict"]["verdict"], 9), c["verdict"]["stability"] != "STABLE",
                                 -(c["verdict"]["score"] or 0)))
    ranked = [{
        "rank": i + 1, "idea_id": c["idea_id"], "title": c["idea"]["title"], "one_liner": c["idea"]["one_liner"],
        "niche": c["idea"].get("niche"), "verdict": c["verdict"]["verdict"], "stability": c["verdict"]["stability"],
        "score": c["verdict"]["score"], "reason": (c["verdict"]["reasons"] or [""])[0],
        "gap_evidence_ids": c["idea"].get("gap_evidence_ids", [])[:3],
    } for i, c in enumerate(ok_cards)]
    return {"ranked": ranked, "cards": ok_cards, "niches": niches, "debate": debate, "failures": failures}
