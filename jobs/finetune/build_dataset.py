"""Build the scorer fine-tuning dataset (guide 6.1).

    python jobs/finetune/build_dataset.py --ideas 70 [--teacher engine|hosted]

1. Samples ideas from the knowledge base (launches, repos and problem posts
   rewritten as ideas), never ones from the labelled set (eval/labelled).
2. Runs the real validators (M9) for each idea with one of four student
   profiles, which gives evidence, features and a draft score for all six
   dimensions. The draft comes from the rubric engine, or from the hosted
   model when --teacher hosted and LLM_PROVIDER is set.
3. Writes one (idea, evidence, dimension) example per score in the chat
   format of guide 6.1, splits 75/25 BY IDEA, and leaves every example
   unchecked: people check at least 60 with review.py; those become the
   evaluation set.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(__file__).parent / "data"

PROFILES = [
    {"skills": ["python", "react"], "hours_per_week": 10, "weeks_available": 12, "team_size": 2, "goal": "portfolio",
     "compute": "laptop", "learning_goals": ["kubernetes"], "interests": []},
    {"skills": ["python"], "hours_per_week": 5, "weeks_available": 8, "team_size": 1, "goal": "course_project",
     "compute": "laptop", "learning_goals": [], "interests": []},
    {"skills": ["python", "react", "ml", "docker"], "hours_per_week": 20, "weeks_available": 16, "team_size": 3,
     "goal": "startup", "compute": "free_gpu", "learning_goals": ["llm"], "interests": []},
    {"skills": ["javascript", "react"], "hours_per_week": 12, "weeks_available": 10, "team_size": 1, "goal": "portfolio",
     "compute": "laptop", "learning_goals": ["python", "ml"], "interests": []},
]


def labelled_titles() -> set[str]:
    doc = yaml.safe_load((ROOT / "eval" / "labelled" / "ideas.yaml").read_text(encoding="utf-8"))
    return {row["idea"]["title"].lower() for row in doc["ideas"]}


def sample_ideas(n: int, seed: int = 7) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from ideagate_common.kbdb import Card, session_factory

    banned = labelled_titles()
    with session_factory()() as session:
        rows = session.execute(select(Card.id, Card.name, Card.summary, Card.problem, Card.customer, Card.kind,
                                      Card.niche_id)).all()
    rng = random.Random(seed)
    rng.shuffle(rows)
    by_niche: Counter[str] = Counter()
    ideas = []
    for r in rows:
        if len(ideas) >= n:
            break
        summary = (r.summary or "").strip()
        if len(summary) < 25 or r.name.lower() in banned or by_niche[r.niche_id or ""] >= 3:
            continue
        by_niche[r.niche_id or ""] += 1
        if r.kind == "complaint":
            idea = {"title": f"A tool for: {summary[:90]}", "one_liner": summary[:300], "problem": (r.problem or summary)[:600],
                    "customer": r.customer or ""}
        else:
            # a launched product re-described as a student's idea (its own card is excluded from evidence below)
            idea = {"title": r.name[:120], "one_liner": summary[:300], "problem": (r.problem or "")[:600],
                    "customer": r.customer or ""}
        ideas.append({"source_card": r.id, "idea": idea})
    return ideas


def idea_split(title: str) -> str:
    # 75 / 25 by idea, so the test split holds enough examples to hand-check 60+
    return "test" if int(hashlib.sha1(title.encode()).hexdigest(), 16) % 4 == 0 else "train"


async def collect(ideas: list[dict[str, Any]], teacher: str) -> list[dict[str, Any]]:
    from ideagate_common.http import ServiceClient
    from ideagate_common.schemas import EvidenceItem, Idea, ScoreRequest, StudentProfile
    from scorer.prompting import short_messages

    client = ServiceClient("validators", timeout=180, retries=1)
    examples = []
    for i, item in enumerate(ideas):
        profile = PROFILES[i % len(PROFILES)]
        body = {"idea": item["idea"], "profile": profile, "engine_only": teacher == "engine"}
        out = await client.post("/scores", json=body)
        for s in out["scores"]:
            dim = s["dimension"]
            evidence = [e for e in out["evidence"].get(dim, []) if e["card_id"] != item["source_card"]][:8]
            if s.get("abstained") or not evidence:
                continue
            req = ScoreRequest(dimension=dim, idea=Idea(**item["idea"]), profile=StudentProfile(**profile),
                               evidence=[EvidenceItem(**e) for e in evidence],
                               features={k: v for k, v in s["features"].items() if k != "rule_trail"})
            target = {"score": s["score"], "confidence": s["confidence"],
                      "evidence_ids": [e for e in s["evidence_ids"] if e in {x["evidence_id"] for x in evidence}][:4],
                      "reason": s["reason"]}
            if not target["evidence_ids"]:
                continue
            examples.append({
                "example_id": f"ex-{hashlib.sha1((item['idea']['title'] + dim).encode()).hexdigest()[:10]}",
                "idea_title": item["idea"]["title"], "dimension": dim, "split": idea_split(item["idea"]["title"]),
                "teacher": "rubric-engine@v1" if teacher == "engine" else s["model"],
                "rubric_version": s["rubric_version"], "checked_by": None, "human_score": None,
                "draft": json.dumps(target),  # the teacher's label, kept even after a person edits the example
                "messages": [*short_messages(req), {"role": "assistant", "content": json.dumps(target)}],
            })
        print(f"{i + 1}/{len(ideas)} {item['idea']['title'][:60]}", file=sys.stderr)
    return examples


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--ideas", type=int, default=70)
    p.add_argument("--teacher", choices=["engine", "hosted"], default="engine")
    a = p.parse_args()
    DATA.mkdir(parents=True, exist_ok=True)
    examples = asyncio.run(collect(sample_ideas(a.ideas), a.teacher))
    with open(DATA / "examples.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for ex in examples:
            fh.write(json.dumps(ex) + "\n")
    for split in ("train", "test"):
        with open(DATA / f"{split}.jsonl", "w", encoding="utf-8", newline="\n") as fh:
            for ex in examples:
                if ex["split"] == split:
                    fh.write(json.dumps({"messages": ex["messages"]}) + "\n")
    dims = Counter(e["dimension"] for e in examples)
    levels = Counter(json.loads(e["messages"][-1]["content"])["score"] for e in examples)
    stats = {"examples": len(examples), "ideas": len({e["idea_title"] for e in examples}),
             "train": sum(e["split"] == "train" for e in examples), "test": sum(e["split"] == "test" for e in examples),
             "by_dimension": dict(dims), "by_score": {str(k): v for k, v in sorted(levels.items())}}
    (DATA / "stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(json.dumps(stats, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
