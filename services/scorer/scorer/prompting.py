"""Prompts for scoring, shared with the fine-tuning pipeline (jobs/finetune).

``short_messages`` is the format the fine-tuned model is trained on (guide
6.1). ``full_messages`` adds the rubric anchors for a general hosted model.
"""

from __future__ import annotations

import json
from typing import Any

from ideagate_common.configfiles import load_prompt, load_rubric
from ideagate_common.schemas import ScoreRequest
from ideagate_common.text import truncate

FEATURE_KEYS_HIDDEN = {"rule_trail", "cite_ids", "competitor_names"}


def _evidence_block(req: ScoreRequest) -> str:
    lines = []
    for e in req.evidence[:10]:
        date = e.published_at.date().isoformat() if e.published_at else "n/a"
        lines.append(f"[{e.evidence_id}] ({e.source}, {e.kind.value}, {date}) {truncate(e.quote, 300)}")
    return "\n".join(lines) or "(none)"


def _features(req: ScoreRequest) -> str:
    feats: dict[str, Any] = {k: v for k, v in req.features.items() if k not in FEATURE_KEYS_HIDDEN
                             and isinstance(v, int | float | str | bool)}
    return json.dumps(feats, sort_keys=True)


def _profile(req: ScoreRequest) -> str:
    if req.profile is None or req.dimension.value not in {"feasibility", "learning"}:
        return ""
    p = req.profile
    return (f"\nSTUDENT: skills={p.skills}, wants to learn={p.learning_goals}, {p.hours_per_week} h/week for "
            f"{p.weeks_available} weeks, team of {p.team_size}, compute={p.compute.value}, goal={p.goal.value}")


def user_content(req: ScoreRequest) -> str:
    return (f"IDEA: {truncate(req.idea.as_text(), 700)}{_profile(req)}\nFEATURES: {_features(req)}\n"
            f"EVIDENCE:\n{_evidence_block(req)}")


def short_messages(req: ScoreRequest) -> list[dict[str, str]]:
    rubric_id = load_rubric(req.dimension.value)["id"]
    return [
        {"role": "system", "content": f"Score the idea on {req.dimension.value} using rubric {rubric_id}. Reply with JSON only."},
        {"role": "user", "content": user_content(req)},
    ]


def full_messages(req: ScoreRequest) -> tuple[list[dict[str, str]], str]:
    rubric = load_rubric(req.dimension.value)
    prompt, prompt_id = load_prompt("scorer")
    anchors = "\n".join(f"  {k}: {v}" for k, v in sorted(rubric["anchors"].items(), reverse=True))
    system = (f"{prompt}\n\nDIMENSION: {req.dimension.value} (rubric {rubric['id']})\n"
              f"QUESTION: {rubric.get('question', '')}\nANCHORS:\n{anchors}")
    return [{"role": "system", "content": system}, {"role": "user", "content": user_content(req)}], prompt_id
