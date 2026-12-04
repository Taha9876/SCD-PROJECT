"""Deterministic rubric application: features -> score, confidence, citations.

This is the fallback when no model is reachable, the teacher that drafts
fine-tuning labels, and the guard rail that keeps a model's score within
reach of the computed features.
"""

from __future__ import annotations

from typing import Any

from ideagate_common.configfiles import load_rubric
from ideagate_common.schemas import DimensionScore, EvidenceItem, ScoreRequest

from .safe_eval import safe_eval

ENGINE_MODEL = "rubric-engine@v1"


def round_half(value: float) -> float:
    return max(0.0, min(5.0, round(value * 2) / 2))


def apply_rules(rubric: dict[str, Any], features: dict[str, Any]) -> tuple[float, list[str]]:
    names = {k: v for k, v in features.items() if isinstance(v, int | float | str | bool)}
    names.setdefault("n_candidates", 0)
    trail: list[str] = []
    score = 0.0
    for rule in rubric.get("rules", []):
        if safe_eval(rule["when"], names):
            score = float(rule["score"])
            trail.append(f"{rule['score']} because {rule['when']}")
            break
    for adj in rubric.get("adjust", []) or []:
        if safe_eval(adj["when"], names):
            score += float(adj["delta"])
            trail.append(f"{adj['delta']:+} because {adj['when']}")
    return round_half(score), trail


def confidence(rubric: dict[str, Any], features: dict[str, Any]) -> float:
    names = {k: v for k, v in features.items() if isinstance(v, int | float | str | bool)}
    names.setdefault("n_candidates", 0)
    expr = rubric.get("confidence", "0.6")
    return round(max(0.05, min(0.95, float(safe_eval(str(expr), names)))), 3)


def cite(evidence: list[EvidenceItem], limit: int = 4) -> list[str]:
    ranked = sorted(evidence, key=lambda e: (-e.score, e.evidence_id))
    return [e.evidence_id for e in ranked if "instruction-like" not in e.flags][:limit]


REASONS = {
    "demand_pain": "{n_sources} source(s) on {n_platforms} platform(s) describe the problem, {complaint_count} as direct requests; niche growth {trend_growth:+.0%}.",
    "competition": "{n_competitors} close competitor(s) ({strong_competitors} strong){top_names}; niche is {niche_status}.",
    "differentiation": "Nearest product similarity {top_similarity:.2f}; {gap_matches} documented gap(s) match; {uncovered_share:.0%} of the idea's features are not covered by the nearest products.",
    "feasibility": "Estimated {est_effort_hours:.0f} h vs {available_hours:.0f} h available ({hours_ratio:.2f}x); skill match {skill_match:.0%}{compute_note}.",
    "risk": "{risk_summary}",
    "learning": "Covers {wanted_skills_covered} skill(s) the student wants and {new_skills} new one(s); depth {depth}{rising_note}.",
}


def reason_text(dimension: str, features: dict[str, Any], ids: list[str]) -> str:
    f = dict(features)
    f.setdefault("top_names", "")
    names = f.get("competitor_names") or []
    if names:
        f["top_names"] = ": " + ", ".join(names[:3])
    f["compute_note"] = "; needs more compute than the student has" if f.get("compute_gap", 0) else ""
    f["rising_note"] = "; rising niche" if f.get("niche_rising") else ""
    try:
        text = REASONS[dimension].format(**f)
    except (KeyError, ValueError):
        text = f"Scored from computed features for {dimension}."
    if ids:
        text += " Evidence: " + ", ".join(f"[{i}]" for i in ids[:4]) + "."
    return text


def score_with_engine(req: ScoreRequest) -> DimensionScore:
    rubric = load_rubric(req.dimension.value)
    if not req.evidence:
        return DimensionScore(
            dimension=req.dimension, score=None, confidence=0.0, abstained=True, features=req.features,
            reason="No evidence was found for this dimension, so the scorer abstains.",
            rubric_version=rubric["id"], model=ENGINE_MODEL,
        )
    features = {**req.features, "n_candidates": req.features.get("n_candidates", len(req.evidence))}
    score, trail = apply_rules(rubric, features)
    ids = req.features.get("cite_ids") or cite(req.evidence)
    ids = [i for i in ids if i in {e.evidence_id for e in req.evidence}][:4] or cite(req.evidence)
    return DimensionScore(
        dimension=req.dimension, score=score, confidence=confidence(rubric, features), evidence_ids=ids,
        features={**req.features, "rule_trail": trail}, reason=reason_text(req.dimension.value, features, ids),
        rubric_version=rubric["id"], model=ENGINE_MODEL,
    )
