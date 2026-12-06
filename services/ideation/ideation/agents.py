"""Ideator, Gap Analyst and Skeptic (M8), plus what-if proposals.

Each agent tries the language model first (through M5) and falls back to a
deterministic version built from the knowledge base when no model is
configured or the reply fails validation. Both paths cite evidence ids, and
both are traced.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from ideagate_common.configfiles import load_prompt
from ideagate_common.http import ServiceClient
from ideagate_common.llm import LLMClient, LLMUnavailable, parse_json_reply
from ideagate_common.relevance import relevance_floor
from ideagate_common.schemas import CardKind, Dimension, Idea, Objection, StudentProfile
from ideagate_common.text import STOPWORDS, content_words, normalize, stable_id, truncate
from ideagate_common.tracing import Tracer

tracer = Tracer("ideation")

CUSTOMERS = [
    ("freelancer", "freelancers"), ("student", "students"), ("teacher", "teachers"), ("developer", "developers"),
    ("engineer", "engineering teams"), ("small business", "small businesses"), ("startup", "startup teams"),
    ("parent", "parents"), ("researcher", "researchers"), ("creator", "content creators"), ("designer", "designers"),
    ("writer", "writers"), ("doctor", "clinicians"), ("landlord", "landlords"), ("recruiter", "recruiters"),
    ("team", "small teams"), ("family", "families"), ("job", "job seekers"), ("homelab", "self-hosters"),
]
SUFFIXES = ["Desk", "Kit", "Lens", "Pilot", "Loop", "Hub", "Flow", "Board", "Mate", "Base"]
QUESTION_FORMS = [
    (r"^(is there|are there)\s+(an?|any)\s+(good\s+)?(tool|app|service|way|software|website|library|product)s?\s+(to|for|that)\s+", ""),
    (r"^(what('s| is| are)?|which)\s+(is\s+)?(the\s+)?(best|good|your favou?rite)\s+(tool|app|way|service|software)s?\s+(to|for)\s+", ""),
    (r"^how (do|does|did|can|should) (you|i|we|people|one)\s+", ""),
    (r"^why (is|are) there no\s+", ""),
    (r"^(looking for|need|want)\s+(an?\s+)?", ""),
    (r"^(anyone|does anyone)\s+(else\s+)?(use|know of|have)\s+(an?\s+)?", ""),
    (r"\?$", ""),
]


def _clean_need(title: str) -> str:
    need = normalize(re.sub(r"^ask hn\s*[:\-–]\s*", "", title, flags=re.I)).rstrip("?").strip()
    lowered = need[0].lower() + need[1:] if need else need
    for pattern, repl in QUESTION_FORMS:
        lowered = re.sub(pattern, repl, lowered, flags=re.I).strip()
    return lowered or need


def _customer(text: str, profile: StudentProfile) -> str:
    low = text.lower()
    for key, label in CUSTOMERS:
        if key in low:
            return label
    if profile.interests:
        return f"people interested in {profile.interests[0]}"
    return "small teams"


NAME_SKIP = set("""handle learn find make keep build manage using work deal need want help start stop best good
    there alternatives based people interested easy simple free open source self hosted""".split())


def _name(need: str, seed: str) -> str:
    words = [w for w in re.findall(r"[a-zA-Z]{4,}", need)
             if w.lower() not in STOPWORDS and w.lower() not in NAME_SKIP][:2]
    suffix = SUFFIXES[int(hashlib.sha1(seed.encode()).hexdigest(), 16) % len(SUFFIXES)]
    base = "".join(w.capitalize() for w in words) or "Idea"
    return f"{base}{suffix}"


async def _llm_json(agent: str, prompt: str, user: str, max_tokens: int = 900) -> dict[str, Any] | None:
    client = LLMClient(agent, service="ideation")
    if not client.available:
        return None
    text, _ = load_prompt(prompt)
    try:
        result = await client.chat([{"role": "system", "content": text}, {"role": "user", "content": user}],
                                   max_tokens=max_tokens, temperature=0.4)
        data = parse_json_reply(result.text)
        return data if isinstance(data, dict) else None
    except (LLMUnavailable, ValueError):
        return None


# ------------------------------------------------------------------ Ideator


def ideas_from_gaps(niches: list[dict[str, Any]], profile: StudentProfile, n: int, exclude: set[str]) -> list[Idea]:
    """Deterministic Ideator: one idea per strongest unused gap, round-robin over niches."""
    queues = [[g for g in n_.get("top_gaps", []) if g["id"] not in exclude] for n_ in niches]
    out: list[Idea] = []
    while len(out) < n and any(queues):
        for niche, queue in zip(niches, queues, strict=True):
            if not queue or len(out) >= n:
                continue
            gap = queue.pop(0)
            need = _clean_need(gap["title"])
            customer = _customer(f"{gap['title']} {gap['statement']}", profile)
            features = [f.strip().capitalize() for f in gap.get("missing_features", [])][:2]
            features = features or [truncate(need, 60).capitalize()]
            features += ["Simple onboarding with import of existing data", "Weekly summary of results"][: 3 - len(features)]
            out.append(Idea(
                title=_name(need, gap["id"]),
                one_liner=truncate(f"Helps {customer} {need}" if not need.lower().startswith(("a ", "an ")) else
                                   f"{need[0].upper()}{need[1:]} for {customer}", 200),
                problem=truncate(f"{gap['title']} {gap['statement']}", 600),
                customer=customer, core_features=features, niche=niche.get("name"),
                gap_evidence_ids=list(gap.get("evidence_ids", []))[:4], source="generated",
                assumptions={"gap_id": gap["id"]},
            ))
    return out


async def ideate(profile: StudentProfile, niches: list[dict[str, Any]], n: int = 6,
                 exclude_gaps: set[str] | None = None, avoid_titles: list[str] | None = None) -> tuple[list[Idea], str]:
    exclude_gaps = exclude_gaps or set()
    async with tracer.step("agent_step", agent="ideator", input={"niches": [x.get("name") for x in niches], "n": n}) as step:
        gaps_block = "\n".join(
            f"[{eid}] niche={niche.get('name')} | {g['title']} | {g['statement']}"
            for niche in niches for g in niche.get("top_gaps", []) if g["id"] not in exclude_gaps
            for eid in g.get("evidence_ids", [])[:1]
        )
        user = (f"STUDENT: skills={profile.skills}, wants={profile.learning_goals}, interests={profile.interests}, "
                f"{profile.hours_per_week} h/week x {profile.weeks_available} weeks, team {profile.team_size}, "
                f"compute={profile.compute.value}, goal={profile.goal.value}\nAVOID (already tried): {avoid_titles or []}\n"
                f"Propose {n} ideas.\nGAPS:\n{gaps_block}")
        valid_ids = {eid for niche in niches for g in niche.get("top_gaps", []) for eid in g.get("evidence_ids", [])}
        data = await _llm_json("ideator", "ideator", user, max_tokens=1400)
        ideas: list[Idea] = []
        if data:
            for raw in data.get("ideas", [])[:n]:
                try:
                    idea = Idea(**{**raw, "source": "generated"})
                except (TypeError, ValueError):
                    continue
                idea.gap_evidence_ids = [i for i in idea.gap_evidence_ids if i in valid_ids]
                if idea.gap_evidence_ids:  # an idea that cites no gap evidence is not accepted
                    ideas.append(idea)
        mode = "llm"
        if not ideas:
            ideas = ideas_from_gaps(niches, profile, n, exclude_gaps)
            mode = "gaps-template"
        step.output = {"mode": mode, "ideas": [i.title for i in ideas]}
        return ideas, mode


# ------------------------------------------------------------------ Gap Analyst


async def analyse_gaps(idea: Idea) -> Idea:
    kb = ServiceClient("kb", timeout=30)
    async with tracer.step("agent_step", agent="gap_analyst", input=idea.title) as step:
        body = await kb.post("/search", json={"query": f"{idea.problem or idea.one_liner} {idea.customer}"[:900],
                                              "top_k": 5, "filters": {"kinds": [CardKind.COMPLAINT.value]}})
        items = [i for i in body["items"] if "instruction-like" not in i.get("flags", [])]
        floor = relevance_floor(body.get("reranker", ""))
        items = [i for i in items if i["score"] >= floor]
        pains = [{"text": truncate(i["quote"], 160), "evidence_ids": [i["evidence_id"]]} for i in items[:3]]
        data = None
        if items:
            block = "\n".join(f"[{i['evidence_id']}] {truncate(i['quote'], 260)}" for i in items)
            data = await _llm_json("gap_analyst", "gap_analyst", f"IDEA: {idea.as_text()}\nCOMPLAINTS:\n{block}", 600)
        extra_features: list[str] = []
        if data:
            valid = {i["evidence_id"] for i in items}
            llm_pains = [p for p in data.get("pain_points", []) if set(p.get("evidence_ids", [])) & valid]
            pains = llm_pains or pains
            extra_features = [str(f)[:80] for f in data.get("missing_features", [])][:2]
        new_ids = [eid for p in pains for eid in p["evidence_ids"]]
        updated = idea.model_copy(update={
            "gap_evidence_ids": list(dict.fromkeys(idea.gap_evidence_ids + new_ids))[:8],
            "core_features": list(dict.fromkeys(idea.core_features + extra_features))[:6],
            "assumptions": {**idea.assumptions, "pain_points": json.dumps(pains)[:1500]},
        })
        step.output = {"pain_points": len(pains), "added_features": extra_features}
        return updated


# ------------------------------------------------------------------ Skeptic


def _oid(*parts: str) -> str:
    return stable_id("obj", *parts, length=8)


async def skeptic_discover(idea: Idea) -> list[Objection]:
    """Objections against a proposed idea: clones and crowded spaces, backed by KB evidence."""
    kb = ServiceClient("kb", timeout=30)
    async with tracer.step("agent_step", agent="skeptic", input=idea.title) as step:
        similar = (await kb.post("/similar", json={"text": idea.as_text(), "top_k": 8}))["items"]
        objections: list[Objection] = []
        if similar and similar[0]["similarity"] >= 0.80:
            top = similar[0]
            objections.append(Objection(
                objection_id=_oid(idea.title, top["card_id"]), idea_title=idea.title,
                dimension=Dimension.DIFFERENTIATION,
                text=f"{top['name']} already does this: {truncate(top['summary'], 200)}",
                evidence_ids=[top["evidence_id"]],
                severity="fatal" if top["similarity"] >= 0.88 else "major",
            ))
        close = [s for s in similar if s["similarity"] >= 0.62]
        if len(close) >= 5:
            first = close[0]
            objections.append(Objection(
                objection_id=_oid(idea.title, "crowded"), idea_title=idea.title, dimension=Dimension.COMPETITION,
                text=(f"Crowded space: {len(close)} similar products, for example {first['name']}: "
                      f"{truncate(first['summary'], 140)}"),
                evidence_ids=[s["evidence_id"] for s in close[:3]], severity="major",
            ))
        llm = await _skeptic_llm(idea, similar[:6])
        objections += [o for o in llm if o.objection_id not in {x.objection_id for x in objections}]
        step.output = [{"dim": o.dimension.value, "severity": o.severity} for o in objections]
        return objections


async def _skeptic_llm(idea: Idea, evidence: list[dict[str, Any]]) -> list[Objection]:
    if not evidence:
        return []
    block = "\n".join(f"[{e['evidence_id']}] {e['name']}: {truncate(e.get('summary', ''), 200)}" for e in evidence)
    data = await _llm_json("skeptic", "skeptic", f"IDEA: {idea.as_text()}\nEVIDENCE:\n{block}", 700)
    if not data:
        return []
    valid = {e["evidence_id"] for e in evidence}
    out = []
    for raw in data.get("objections", [])[:4]:
        ids = [i for i in raw.get("evidence_ids", []) if i in valid]
        try:
            dim = Dimension(raw.get("dimension"))
        except ValueError:
            continue
        if ids:
            out.append(Objection(objection_id=_oid(idea.title, raw.get("text", "")), idea_title=idea.title,
                                 dimension=dim, text=str(raw.get("text", ""))[:400], evidence_ids=ids,
                                 severity=raw.get("severity", "major") if raw.get("severity") in {"minor", "major", "fatal"} else "major"))
    return out


async def skeptic_scores(idea: Idea, scores: list[dict[str, Any]], evidence: dict[str, list[dict[str, Any]]],
                         nearest: list[dict[str, Any]]) -> list[Objection]:
    """Validate step 6: argue against the strongest scores with evidence."""
    by_dim = {s["dimension"]: s for s in scores}
    out: list[Objection] = []
    async with tracer.step("agent_step", agent="skeptic", tool="challenge_scores", input=idea.title) as step:
        strong = [n for n in nearest if n["similarity"] >= 0.6]
        comp = by_dim.get("competition", {})
        if (comp.get("score") or 0) >= 3 and strong:
            s = strong[0]
            out.append(Objection(objection_id=_oid(idea.title, "comp", s["card_id"]), idea_title=idea.title,
                                 dimension=Dimension.COMPETITION,
                                 text=f"{s['name']} is a direct competitor: {truncate(s['summary'], 160)}",
                                 evidence_ids=[s["evidence_id"]], severity="major"))
        diff = by_dim.get("differentiation", {})
        if (diff.get("score") or 0) >= 3 and nearest and nearest[0]["similarity"] >= 0.7:
            s = nearest[0]
            out.append(Objection(objection_id=_oid(idea.title, "diff", s["card_id"]), idea_title=idea.title,
                                 dimension=Dimension.DIFFERENTIATION,
                                 text=f"{s['name']} already covers this: {truncate(s['summary'], 160)}",
                                 evidence_ids=[s["evidence_id"]], severity="major"))
        demand = by_dim.get("demand_pain", {})
        if (demand.get("score") or 0) >= 3:
            old = [e for e in evidence.get("demand_pain", [])
                   if e.get("published_at") and str(e["published_at"])[:4].isdigit() and int(str(e["published_at"])[:4]) <= 2023]
            if old:
                e = old[0]
                out.append(Objection(objection_id=_oid(idea.title, "old", e["evidence_id"]), idea_title=idea.title,
                                     dimension=Dimension.DEMAND_PAIN,
                                     text=f"Some demand evidence is old ({str(e['published_at'])[:4]}): {truncate(e['quote'], 140)}",
                                     evidence_ids=[e["evidence_id"]], severity="minor"))
        if not out:
            llm = await _skeptic_llm(idea, nearest[:5])
            out = [o for o in llm if (by_dim.get(o.dimension.value, {}).get("score") or 0) >= 2.5]
        step.output = [{"dim": o.dimension.value, "text": o.text[:80]} for o in out]
        return out


# ------------------------------------------------------------------ what would make this GO


def proposals_offline(idea: Idea, changes: list[dict[str, Any]], context: dict[str, Any],
                      profile: StudentProfile) -> list[dict[str, Any]]:
    gaps = context.get("gaps", [])
    nearest = context.get("nearest_products", [])
    out = []
    for change in changes[:3]:
        dim = change.get("dimension")
        p: dict[str, Any] = {"dimension": dim, "target": change}
        if dim == "competition":
            segment = idea.customer or _customer(idea.as_text(), profile)
            niche_word = next(iter(sorted(content_words(idea.problem or idea.one_liner))), "")
            focus = f"{segment} who need {niche_word}" if niche_word else segment
            p.update(change=f"Narrow to a less crowded segment: {focus}, instead of competing with "
                            f"{', '.join(n['name'] for n in nearest[:2]) or 'general tools'}.",
                     title=f"{idea.title} for {segment.title()}"[:140], customer=focus,
                     one_liner=truncate(f"{idea.one_liner} Built only for {focus}.", 380),
                     assumptions={**idea.assumptions, "segment": focus})
        elif dim == "differentiation":
            gap = gaps[0] if gaps else None
            feature = (gap.get("missing_features") or [gap["title"]])[0] if gap else "a workflow the nearest products lack"
            p.update(change=f"Add the missing feature people ask for: {truncate(feature, 90)}.",
                     core_features=list(dict.fromkeys(idea.core_features + [truncate(str(feature).capitalize(), 90)]))[:6],
                     gap_evidence_ids=list(dict.fromkeys(idea.gap_evidence_ids + (gap.get("evidence_ids", []) if gap else [])))[:8])
        elif dim == "feasibility":
            p.update(change="Cut the first version to the two core features and ship an MVP first.",
                     core_features=idea.core_features[:2] or idea.core_features,
                     assumptions={**idea.assumptions, "scope": "mvp"})
        elif dim == "demand_pain":
            gap = gaps[0] if gaps else None
            p.update(change=("Target the users in the strongest complaint thread: " + truncate(gap["title"], 100)) if gap
                     else "Target the users with the most reported pain.",
                     problem=truncate(f"{gap['title']}. {idea.problem}", 600) if gap else idea.problem,
                     gap_evidence_ids=list(dict.fromkeys(idea.gap_evidence_ids + (gap.get("evidence_ids", []) if gap else [])))[:8])
        elif dim == "risk":
            p.update(change="Avoid storing sensitive data and depending on one platform: keep data on the user's device.",
                     assumptions={**idea.assumptions, "data": "none", "platform": "no"})
        elif dim == "learning":
            skill = (profile.learning_goals or ["a skill you want to learn"])[0]
            p.update(change=f"Build one core feature with {skill} so the project teaches what you want to learn.",
                     core_features=list(dict.fromkeys(idea.core_features + [f"Core feature built with {skill}"]))[:6])
        else:
            p.update(change=change.get("change", "Apply the engine's suggested change."))
        p["proposal_id"] = stable_id("prop", idea.title, str(dim), p["change"], length=8)
        out.append(p)
    return out


async def whatif_proposals(idea: Idea, changes: list[dict[str, Any]], context: dict[str, Any],
                           profile: StudentProfile) -> tuple[list[dict[str, Any]], str]:
    async with tracer.step("agent_step", agent="whatif", input={"idea": idea.title, "targets": changes[:3]}) as step:
        base = proposals_offline(idea, changes, context, profile)
        ctx_block = json.dumps({"gaps": [g.get("title") for g in context.get("gaps", [])[:4]],
                                "competitors": [n.get("name") for n in context.get("nearest_products", [])[:4]],
                                "niche": (context.get("niche") or {}).get("name")})
        data = await _llm_json("whatif", "whatif", f"IDEA: {idea.model_dump_json()}\nTARGET: {json.dumps(changes[:3])}\n"
                                                   f"CONTEXT: {ctx_block}", 900)
        mode = "template"
        if data and data.get("proposals"):
            llm_props = []
            for raw, fallback in zip(data["proposals"], base, strict=False):
                prop = {**fallback, **{k: v for k, v in raw.items() if k in {"change", "title", "one_liner", "customer",
                                                                             "core_features", "assumptions"}}}
                prop["proposal_id"] = stable_id("prop", idea.title, str(prop.get("dimension")), str(prop["change"]), length=8)
                llm_props.append(prop)
            if llm_props:
                base, mode = llm_props, "llm"
        step.output = {"mode": mode, "proposals": [p["change"][:80] for p in base]}
        return base, mode
