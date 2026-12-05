"""Computed features: numbers calculated in code, never by a model.

Pure functions over the idea, the profile and data from M6/M7, so they are
unit-tested directly. Lexicons and constants come from config/features.yaml.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from ideagate_common.configfiles import load_yaml
from ideagate_common.schemas import EvidenceItem, Idea, StudentProfile
from ideagate_common.text import content_words


def cfg() -> dict[str, Any]:
    return load_yaml("features.yaml")


def _text(idea: Idea) -> str:
    return idea.as_text().lower()


def _has(text: str, keyword: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(keyword.lower()) + r"(?![a-z0-9])", text) is not None


# ------------------------------------------------------------------ feasibility / learning


def matched_complexity(idea: Idea) -> dict[str, dict[str, Any]]:
    text = _text(idea)
    return {name: spec for name, spec in cfg()["effort"]["complexity"].items()
            if any(_has(text, k) for k in spec["keywords"])}


def student_skills(profile: StudentProfile) -> set[str]:
    have = set()
    for skill, words in cfg()["skills"].items():
        if any(w in profile.skills or any(w == s or w in s.split() for s in profile.skills) for w in words):
            have.add(skill)
    return have


def wanted_skills(profile: StudentProfile) -> set[str]:
    out = set()
    for skill, words in cfg()["skills"].items():
        goals = " ".join(profile.learning_goals)
        if skill in profile.learning_goals or any(_has(goals, w) for w in words):
            out.add(skill)
    return out


def required_skills(idea: Idea) -> set[str]:
    req = set(cfg().get("required_always", []))
    for spec in matched_complexity(idea).values():
        if spec.get("skill"):
            req.add(spec["skill"])
    if any(_has(_text(idea), w) for w in ("kubernetes", "deploy", "scale", "infrastructure", "ci/cd")):
        req.add("devops")
    return req


def feature_count(idea: Idea) -> int:
    if idea.core_features:
        return len(idea.core_features)
    parts = re.split(r",|;| and | plus ", idea.one_liner or "")
    return max(cfg()["effort"]["default_features"], min(6, len([p for p in parts if len(p.split()) >= 2])))


def effort(idea: Idea, profile: StudentProfile) -> dict[str, Any]:
    e = cfg()["effort"]
    n = feature_count(idea)
    multiplier = 1.0
    matched = matched_complexity(idea)
    for spec in matched.values():
        multiplier *= float(spec["multiplier"])
    multiplier = min(multiplier, 3.0)
    required = required_skills(idea)
    have = student_skills(profile)
    missing = required - have
    skill_match = 1.0 - len(missing) / max(len(required), 1)
    scope = idea.assumptions.get("scope", "")
    scope_factor = e["mvp_scope_factor"] if scope == "mvp" else e["full_scope_factor"] if scope == "full" else 1.0
    hours = (e["setup_hours"] + e["hours_per_feature"] * n) * multiplier
    hours *= 1 + e["skill_gap_factor"] * (len(missing) / max(len(required), 1))
    hours *= scope_factor
    rank = cfg()["compute_rank"]
    need = max([rank.get(spec.get("compute", "laptop"), 0) for spec in matched.values()] + [0])
    compute_gap = 1 if need > rank.get(profile.compute.value, 0) else 0
    available = profile.available_hours
    return {
        "est_effort_hours": round(hours, 1),
        "available_hours": round(available, 1),
        "hours_ratio": round(available / hours, 3) if hours else 0.0,
        "n_features": n,
        "complexity": sorted(matched),
        "required_skills": sorted(required),
        "missing_skills": sorted(missing),
        "skill_match": round(skill_match, 3),
        "compute_gap": compute_gap,
        "scope": scope or "as described",
    }


def learning(idea: Idea, profile: StudentProfile, niche_status: str | None) -> dict[str, Any]:
    required = required_skills(idea)
    want = wanted_skills(profile)
    have = student_skills(profile)
    depth_skills = set(cfg().get("depth_skills", []))
    depth = len((required | set(matched_complexity(idea))) & (depth_skills | {"realtime", "llm"}))
    return {
        "wanted_skills_covered": len(required & want),
        "new_skills": len(required - have),
        "depth": depth,
        "niche_rising": 1 if niche_status == "rising" else 0,
        "skills_taught": sorted(required),
    }


# ------------------------------------------------------------------ risk


def risk(idea: Idea) -> dict[str, Any]:
    text = _text(idea)
    r = cfg()["risk"]
    blockers = [b["name"] for b in r["blockers"] if re.search(b["pattern"], text, re.I)]
    flags: dict[str, list[str]] = {}
    for group, patterns in r["flags"].items():
        hits = [m.group(0) for p in patterns if (m := re.search(p, text, re.I))]
        flags[group] = hits
    data = idea.assumptions.get("data", "")
    if data == "sensitive" and not flags["privacy"]:
        flags["privacy"] = ["stores sensitive data (from clarifying answer)"]
    elif data == "personal" and not flags["privacy"]:
        flags["privacy"] = ["stores personal data (from clarifying answer)"]
    if idea.assumptions.get("platform") == "yes" and not flags["platform"]:
        flags["platform"] = ["depends on one platform (from clarifying answer)"]
    concerns = [f"{g}: {', '.join(sorted(set(h)))}" for g, h in flags.items() if h]
    summary = ("Concerns: " + "; ".join(concerns) + ".") if concerns else "No legal, privacy, safety or platform-dependency concern found."
    if blockers:
        summary = "Blocker: " + "; ".join(blockers) + ". " + summary
    return {
        "privacy_flags": min(len(flags["privacy"]), 2),
        "legal_flags": min(len(flags["legal"]), 2),
        "safety_flags": min(len(flags["safety"]), 2),
        "platform_flags": min(len(flags["platform"]), 1),
        "blockers": len(blockers),
        "blocker_names": blockers,
        "risk_summary": summary,
    }


# ------------------------------------------------------------------ demand


def engagement(items: list[EvidenceItem]) -> float:
    total = 0.0
    for e in items:
        total += math.log1p(e.signals.get("points", 0)) + 0.5 * math.log1p(e.signals.get("comments", 0))
    return round(total, 2)


def demand(evidence: list[EvidenceItem], trend_growth: float, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    cards = {e.card_id for e in evidence}
    platforms = {e.source for e in evidence}
    complaints = [e for e in evidence if e.kind.value == "complaint"]
    recent = [e for e in evidence if e.published_at and (now - _aware(e.published_at)) < timedelta(days=365)]
    return {
        "n_sources": len(cards),
        "n_platforms": len(platforms),
        "complaint_count": len({e.card_id for e in complaints}),
        "engagement": engagement(complaints),
        "trend_growth": round(trend_growth, 3),
        "recent_share": round(len(recent) / len(evidence), 3) if evidence else 0.0,
    }


def _aware(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


# ------------------------------------------------------------------ competition / differentiation


def is_strong(item: dict[str, Any]) -> bool:
    s = item.get("signals") or {}
    t = cfg()["retrieval"]["strong_signals"]
    if item.get("source") == "ycombinator" and s.get("active", 1) >= 1:
        return True
    return (s.get("stars", 0) >= t["stars"] or s.get("points", 0) >= t["points"]
            or s.get("top_company", 0) >= t["top_company"] or s.get("team_size", 0) >= t["team_size"])


def competition(similar: list[dict[str, Any]], niche: dict[str, Any] | None,
                searched: list[EvidenceItem] | None = None) -> dict[str, Any]:
    """Close competitors: products very similar to the idea (cosine) or ranked highly
    relevant by the cross-encoder; counted once per card."""
    threshold = cfg()["retrieval"]["competitor_similarity"]
    close = [s for s in similar if s["similarity"] >= threshold]
    seen = {s["card_id"] for s in close}
    for e in searched or []:
        if e.card_id not in seen:
            seen.add(e.card_id)
            close.append({"card_id": e.card_id, "name": e.card_name, "source": e.source, "signals": e.signals,
                          "similarity": 0.0, "evidence_id": e.evidence_id})
    strong = [s for s in close if is_strong(s)]
    return {
        "n_competitors": len(close),
        "strong_competitors": len(strong),
        "top_similarity": round(similar[0]["similarity"], 3) if similar else 0.0,
        "saturation_percentile": float((niche or {}).get("saturation_percentile", 0.0)),
        "niche_status": (niche or {}).get("status", "unknown"),
        "competitor_names": [s["name"] for s in close[:5]],
        "n_candidates": len(similar) + len(searched or []),
    }


def uncovered_share(idea: Idea, competitor_texts: list[str]) -> float:
    idea_terms = content_words(" ".join(idea.core_features) or idea.one_liner or idea.title)
    if not idea_terms:
        return 0.0
    covered = set()
    for text in competitor_texts:
        covered |= content_words(text)
    return round(len(idea_terms - covered) / len(idea_terms), 3)


def differentiation(idea: Idea, similar: list[dict[str, Any]], gaps: list[dict[str, Any]]) -> dict[str, Any]:
    top3 = [f"{s.get('name', '')} {s.get('summary', '')}" for s in similar[:3]]
    gap_matches = [g for g in gaps if g.get("overlap", 0) >= 2 or g.get("id") in idea.gap_evidence_ids
                   or set(g.get("evidence_ids", [])) & set(idea.gap_evidence_ids)]
    return {
        "top_similarity": round(similar[0]["similarity"], 3) if similar else 0.0,
        "gap_matches": len(gap_matches),
        "uncovered_share": uncovered_share(idea, top3),
        "matched_gaps": [g["title"] for g in gap_matches[:3]],
        "n_candidates": len(similar),
    }
