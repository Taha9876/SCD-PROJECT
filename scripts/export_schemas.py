"""Export the shared data contracts (guide Section 2) as JSON Schema files into schemas/.

    python scripts/export_schemas.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "libs" / "common"))

from ideagate_common import schemas  # noqa: E402

MODELS = {
    "idea_card": schemas.IdeaCard, "student_profile": schemas.StudentProfile, "idea": schemas.Idea,
    "evidence_item": schemas.EvidenceItem, "dimension_score": schemas.DimensionScore, "verdict": schemas.Verdict,
    "trace_record": schemas.TraceRecord, "gate_inputs": schemas.GateInputs, "search_request": schemas.SearchRequest,
    "score_request": schemas.ScoreRequest, "verdict_request": schemas.VerdictRequest, "claim": schemas.Claim,
    "objection": schemas.Objection, "fetch_request": schemas.FetchRequest,
}


def main() -> None:
    out = ROOT / "schemas"
    out.mkdir(exist_ok=True)
    for name, model in MODELS.items():
        (out / f"{name}.schema.json").write_text(json.dumps(model.model_json_schema(), indent=1) + "\n", encoding="utf-8")
    print(f"wrote {len(MODELS)} schemas to {out}")


if __name__ == "__main__":
    main()
