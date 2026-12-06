"""Hand-check drafted labels (guide 6.1 step 2: at least 60).

    python jobs/finetune/review.py --who member1 [--split test] [--limit 30]

Shows each unchecked example (idea, features, evidence, draft score) and asks
for the score a person would give. Enter keeps the draft, a number replaces
it, "s" skips, "q" quits. Checked examples record who checked them and the
human score; evaluate.py uses only checked test examples.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

DATA = Path(__file__).parent / "data"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--who", required=True, help="who is checking (member1, member2)")
    p.add_argument("--split", default="test")
    p.add_argument("--limit", type=int, default=30)
    a = p.parse_args()
    path = DATA / "examples.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    todo = [r for r in rows if r["split"] == a.split and not r["checked_by"]][: a.limit]
    done = 0
    for r in todo:
        draft = json.loads(r["messages"][-1]["content"])
        print("=" * 100)
        print(f"[{r['example_id']}] {r['dimension']}  (rubric {r['rubric_version']})")
        print(r["messages"][1]["content"][:2500])
        print(f"\nDRAFT: score {draft['score']}  ids {draft['evidence_ids']}\n  {draft['reason']}")
        answer = input("your score (Enter = keep draft, s = skip, q = quit): ").strip().lower()
        if answer == "q":
            break
        if answer == "s":
            continue
        score = draft["score"] if answer == "" else max(0.0, min(5.0, round(float(answer) * 2) / 2))
        r["human_score"] = score
        r["checked_by"] = a.who
        r["checked_at"] = datetime.now(UTC).isoformat()
        if score != draft["score"]:
            draft["score"] = score
            r["messages"][-1]["content"] = json.dumps(draft)
        done += 1
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    checked = sum(1 for r in rows if r["checked_by"])
    print(f"checked {done} now, {checked} in total (target: 60 or more)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
