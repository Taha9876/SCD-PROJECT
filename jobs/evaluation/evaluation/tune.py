"""Tune T_go, T_no, the floor and the confidence cut on the labelled set (guide Section 10).

Re-runs the deterministic engine on the scores the harness recorded, so a
grid search costs nothing. Calling GO on an idea people marked NO-GO is worse
than missing a good idea, so each false GO costs two points. Ties go to the
values closest to the starting ones, which keeps the fit from chasing noise.
"""

from __future__ import annotations

import itertools
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from ideagate_common.configfiles import config_version, load_yaml
from ideagate_common.schemas import DimensionScore, GateInputs, StudentProfile
from verdict.engine import EngineConfig, evaluate

from .harness import LABELS, summarise

GRID = {
    "t_go": [60.0, 62.5, 65.0, 67.5, 70.0, 72.5, 75.0],
    "t_no": [40.0, 42.5, 45.0, 47.5, 50.0, 52.5, 55.0],
    "floor": [1.0, 1.5, 2.0],
    "min_confidence": [0.45, 0.5, 0.55],
}


def replay(items: list[dict[str, Any]], cfg: EngineConfig) -> list[tuple[str, str]]:
    pairs = []
    for it in items:
        inputs = it.get("engine_inputs")
        if not inputs or not inputs.get("gate_inputs") or it["system"] not in LABELS:
            continue
        v = evaluate([DimensionScore(**s) for s in inputs["scores"]], StudentProfile(**inputs["profile"]),
                     GateInputs(**inputs["gate_inputs"]), cfg)
        pairs.append((it["human"], v.verdict.value))
    return pairs


def objective(pairs: list[tuple[str, str]]) -> float:
    s = summarise(pairs)
    return s["agreement"] * s["n"] - 2 * s["false_go"]


def tune(report_path: Path) -> dict[str, Any]:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    items = report["items"]
    base = EngineConfig.from_dict(load_yaml("verdict.yaml"), config_hash=config_version("verdict.yaml"))
    before = replay(items, base)
    best: tuple[float, float, EngineConfig] | None = None
    for t_go, t_no, floor, conf in itertools.product(*GRID.values()):
        if t_no >= t_go:
            continue
        cfg = replace(base, t_go=t_go, t_no=t_no, floor=floor, min_confidence=conf)
        score = objective(replay(items, cfg))
        distance = abs(t_go - base.t_go) / 10 + abs(t_no - base.t_no) / 10 + abs(floor - base.floor) + abs(conf - base.min_confidence) * 10
        key = (score, -distance)
        if best is None or key > (best[0], best[1]):
            best = (score, -distance, cfg)
    assert best is not None
    chosen = best[2]
    after = replay(items, chosen)
    return {
        "labelled_items": len(before),
        "before": {"values": {"T_go": base.t_go, "T_no": base.t_no, "floor": base.floor,
                              "min_confidence": base.min_confidence}, **summarise(before)},
        "after": {"values": {"T_go": chosen.t_go, "T_no": chosen.t_no, "floor": chosen.floor,
                             "min_confidence": chosen.min_confidence}, **summarise(after)},
        "objective": "agreed items - 2 x false GO; ties broken towards the starting values",
        "grid": GRID,
    }
