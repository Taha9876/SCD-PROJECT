"""Deterministic verdict rules (description Section 5).

Plain code, no model, no randomness: the same input always gives the same
output. The order follows Figure 4: hard gates first, then the weighted
score, the confidence check, thresholds and floors, then the sensitivity
check and the search for the smallest change that would make the idea GO.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any

from ideagate_common.schemas import (
    DIMENSIONS,
    FLOOR_DIMENSIONS,
    Dimension,
    DimensionScore,
    GateInputs,
    Objection,
    ScoreAdjustment,
    Sensitivity,
    SensitivityFlip,
    Stability,
    StudentProfile,
    Verdict,
    VerdictLabel,
    WhatIfChange,
)

EPS = 1e-9


@dataclass(frozen=True)
class EngineConfig:
    presets: dict[str, dict[str, float]]
    t_go: float = 70.0
    t_no: float = 50.0
    floor: float = 1.5
    conf_mean_weight: float = 0.7
    conf_sources_weight: float = 0.3
    conf_sources_full: int = 5
    min_confidence: float = 0.5
    min_sources: int = 3
    min_platforms: int = 2
    max_effort_ratio: float = 1.0
    duplicate_min_differentiation: float = 3.0
    challenge_step: float = 0.5
    challenge_max_drop: float = 1.0
    challenge_conf_step: float = 0.1
    weight_shift: float = 0.2
    score_shift: float = 1.0
    whatif_step: float = 0.5
    whatif_max_delta: float = 2.5
    engine_version: str = "m11@v1"
    weights_version: str = "w1"
    config_hash: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any], config_hash: str = "") -> EngineConfig:
        th = raw.get("thresholds", {})
        conf = raw.get("confidence", {})
        gates = raw.get("gates", {})
        ch = raw.get("challenge", {})
        sens = raw.get("sensitivity", {})
        wi = raw.get("whatif", {})
        presets = {goal: {k: float(v) for k, v in w.items()} for goal, w in raw["presets"].items()}
        for goal, weights in presets.items():
            validate_weights(weights, where=f"preset {goal}")
        return cls(
            presets=presets,
            t_go=float(th.get("T_go", 70)),
            t_no=float(th.get("T_no", 50)),
            floor=float(th.get("floor", 1.5)),
            conf_mean_weight=float(conf.get("mean_weight", 0.7)),
            conf_sources_weight=float(conf.get("sources_weight", 0.3)),
            conf_sources_full=int(conf.get("sources_full", 5)),
            min_confidence=float(conf.get("min_confidence", 0.5)),
            min_sources=int(gates.get("evidence", {}).get("min_sources", 3)),
            min_platforms=int(gates.get("evidence", {}).get("min_platforms", 2)),
            max_effort_ratio=float(gates.get("feasibility", {}).get("max_effort_ratio", 1.0)),
            duplicate_min_differentiation=float(gates.get("duplicate", {}).get("min_differentiation", 3.0)),
            challenge_step=float(ch.get("score_step", 0.5)),
            challenge_max_drop=float(ch.get("max_score_drop", 1.0)),
            challenge_conf_step=float(ch.get("confidence_step", 0.1)),
            weight_shift=float(sens.get("weight_shift", 0.2)),
            score_shift=float(sens.get("score_shift", 1.0)),
            whatif_step=float(wi.get("step", 0.5)),
            whatif_max_delta=float(wi.get("max_delta", 2.5)),
            engine_version=str(raw.get("engine_version", "m11@v1")),
            weights_version=str(raw.get("weights_version", "w1")),
            config_hash=config_hash,
        )

    @property
    def thresholds(self) -> dict[str, float]:
        return {"T_go": self.t_go, "T_no": self.t_no, "floor": self.floor}


class WeightsError(ValueError):
    pass


def validate_weights(weights: dict[str, float], where: str = "weights") -> None:
    missing = [d.value for d in DIMENSIONS if d.value not in weights]
    if missing:
        raise WeightsError(f"{where}: missing {missing}")
    if any(w < 0 for w in weights.values()):
        raise WeightsError(f"{where}: negative weight")
    total = sum(weights[d.value] for d in DIMENSIONS)
    if abs(total - 100) > 1e-6:
        raise WeightsError(f"{where}: weights add to {total}, not 100")


def weights_for(profile: StudentProfile, cfg: EngineConfig, override: dict[str, float] | None = None) -> dict[str, float]:
    if override:
        weights = {d.value: float(override[d.value]) for d in DIMENSIONS if d.value in override}
        validate_weights(weights, where="override")
        return weights
    return dict(cfg.presets[profile.goal.value])


def weighted_score(scores: dict[str, float], weights: dict[str, float]) -> float:
    """Sum of weight x score, scaled to 0-100 (a 5 everywhere gives 100)."""
    total_w = sum(weights[d.value] for d in DIMENSIONS)
    raw = sum(weights[d.value] * scores[d.value] for d in DIMENSIONS)
    return round(raw / total_w * 20.0, 4)


def overall_confidence(confidences: dict[str, float], n_sources: int, cfg: EngineConfig) -> float:
    mean = sum(confidences[d.value] for d in DIMENSIONS) / len(DIMENSIONS)
    value = cfg.conf_mean_weight * mean + cfg.conf_sources_weight * min(1.0, n_sources / cfg.conf_sources_full)
    return round(value, 4)


def shift_weight(weights: dict[str, float], dim: str, factor: float) -> dict[str, float]:
    """Move one weight by ``factor`` and share the difference over the others in proportion."""
    new = dict(weights)
    old = weights[dim]
    new[dim] = old * (1 + factor)
    diff = old - new[dim]
    others = [d.value for d in DIMENSIONS if d.value != dim]
    others_total = sum(weights[o] for o in others)
    for o in others:
        share = weights[o] / others_total if others_total else 1 / len(others)
        new[o] = weights[o] + diff * share
    return new


@dataclass
class Decision:
    verdict: VerdictLabel
    score: float | None
    gates: dict[str, str] = field(default_factory=dict)
    gate_notes: dict[str, str] = field(default_factory=dict)
    weakest: str | None = None
    reasons: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    decided_by_gate: bool = False


def check_gates(scores: Mapping[str, float | None], gi: GateInputs, cfg: EngineConfig) -> Decision | None:
    """Gates in the order of Figure 4. Returns the decision if a gate fails."""
    gates = {"evidence": "skipped", "feasibility": "skipped", "risk": "skipped", "duplicate": "skipped"}
    notes: dict[str, str] = {}

    if gi.n_sources < cfg.min_sources or gi.n_platforms < cfg.min_platforms:
        gates["evidence"] = "fail"
        need = []
        if gi.n_sources < cfg.min_sources:
            need.append(f"{cfg.min_sources - gi.n_sources} more independent source(s)")
        if gi.n_platforms < cfg.min_platforms:
            need.append(f"{cfg.min_platforms - gi.n_platforms} more platform(s)")
        notes["evidence"] = (
            f"found {gi.n_sources} source(s) on {gi.n_platforms} platform(s); "
            f"needs {cfg.min_sources}+ sources on {cfg.min_platforms}+ platforms"
        )
        return Decision(
            VerdictLabel.INSUFFICIENT_EVIDENCE, None, gates, notes,
            reasons=["Evidence gate failed: " + notes["evidence"]],
            missing=need, decided_by_gate=True,
        )
    gates["evidence"] = "pass"

    if gi.available_hours <= 0 or gi.est_effort_hours > gi.available_hours * cfg.max_effort_ratio + EPS:
        gates["feasibility"] = "fail"
        gap = gi.est_effort_hours - gi.available_hours * cfg.max_effort_ratio
        notes["feasibility"] = (
            f"estimated {gi.est_effort_hours:.0f} h of work vs {gi.available_hours:.0f} h available "
            f"(short by {gap:.0f} h)"
        )
        return Decision(
            VerdictLabel.NO_GO, None, gates, notes,
            reasons=["Too big for this student: " + notes["feasibility"]], decided_by_gate=True,
        )
    gates["feasibility"] = "pass"

    if gi.risk_blockers:
        gates["risk"] = "fail"
        notes["risk"] = "blocker: " + "; ".join(gi.risk_blockers)
        return Decision(
            VerdictLabel.NO_GO, None, gates, notes,
            reasons=["Risk gate failed, " + notes["risk"]], decided_by_gate=True,
        )
    gates["risk"] = "pass"

    if gi.duplicate_of:
        diff = scores.get(Dimension.DIFFERENTIATION.value)
        if diff is None or diff < cfg.duplicate_min_differentiation - EPS:
            gates["duplicate"] = "fail"
            notes["duplicate"] = (
                f"'{gi.duplicate_of}' already offers the same core features to the same user "
                f"(similarity {gi.duplicate_similarity:.2f}); differentiation "
                f"{'n/a' if diff is None else f'{diff:.1f}'} < {cfg.duplicate_min_differentiation:.0f}"
            )
            return Decision(
                VerdictLabel.NO_GO, None, gates, notes,
                reasons=["Duplicate of an existing product: " + notes["duplicate"]], decided_by_gate=True,
            )
        notes["duplicate"] = f"close to '{gi.duplicate_of}' but differentiation {diff:.1f} is enough"
    gates["duplicate"] = "pass"
    return Decision(VerdictLabel.GO, None, gates, notes)


def weakest_dimension(scores: dict[str, float], weights: dict[str, float]) -> str:
    # Lowest score; ties go to the dimension with the larger weight (it costs more).
    return min(FLOOR_DIMENSIONS, key=lambda d: (scores[d.value], -weights[d.value], d.value)).value


def classify(score: float, scores: dict[str, float], weights: dict[str, float], cfg: EngineConfig) -> tuple[VerdictLabel, str]:
    weakest = weakest_dimension(scores, weights)
    floor_breach = [d.value for d in FLOOR_DIMENSIONS if scores[d.value] < cfg.floor - EPS]
    if score >= cfg.t_go - EPS and not floor_breach:
        return VerdictLabel.GO, weakest
    if score >= cfg.t_no - EPS:
        return VerdictLabel.PIVOT, (floor_breach[0] if floor_breach else weakest)
    return VerdictLabel.NO_GO, weakest


def decide(
    scores: Mapping[str, float | None],
    confidences: dict[str, float],
    weights: dict[str, float],
    gi: GateInputs,
    cfg: EngineConfig,
) -> Decision:
    gated = check_gates(scores, gi, cfg)
    if gated is not None and gated.decided_by_gate:
        return gated
    assert gated is not None
    abstained = [d.value for d in DIMENSIONS if scores.get(d.value) is None]
    if abstained:
        return Decision(
            VerdictLabel.INSUFFICIENT_EVIDENCE, None, gated.gates, gated.gate_notes,
            reasons=["No evidence-backed score for: " + ", ".join(abstained)],
            missing=[f"evidence for {d}" for d in abstained],
        )
    full = {k: float(v) for k, v in scores.items() if v is not None}
    score = weighted_score(full, weights)
    conf = overall_confidence(confidences, gi.n_sources, cfg)
    if conf < cfg.min_confidence - EPS:
        low = sorted(DIMENSIONS, key=lambda d: confidences[d.value])[:2]
        return Decision(
            VerdictLabel.INSUFFICIENT_EVIDENCE, score, gated.gates, gated.gate_notes,
            reasons=[f"Overall confidence {conf:.2f} is below {cfg.min_confidence:.2f}"],
            missing=[f"stronger evidence for {d.value} (confidence {confidences[d.value]:.2f})" for d in low],
        )
    label, weakest = classify(score, full, weights, cfg)
    reasons = [f"Weighted score {score:.1f} (GO needs {cfg.t_go:g}, NO-GO below {cfg.t_no:g})"]
    if label is not VerdictLabel.GO:
        reasons.append(f"Weakest dimension: {weakest} ({full[weakest]:.1f})")
    return Decision(label, score, gated.gates, gated.gate_notes, weakest=weakest, reasons=reasons)


def sensitivity(
    scores: dict[str, float],
    confidences: dict[str, float],
    weights: dict[str, float],
    gi: GateInputs,
    cfg: EngineConfig,
    base: VerdictLabel,
) -> Sensitivity:
    runs: list[tuple[str, Decision]] = []
    for d in DIMENSIONS:
        for sign in (-1, 1):
            w = shift_weight(weights, d.value, sign * cfg.weight_shift)
            label = f"weight {d.value} {'+' if sign > 0 else '-'}{cfg.weight_shift:.0%}"
            runs.append((label, decide(dict(scores), confidences, w, gi, cfg)))
    least = min(DIMENSIONS, key=lambda d: (confidences[d.value], d.value)).value
    for sign in (-1, 1):
        s = dict(scores)
        s[least] = min(5.0, max(0.0, s[least] + sign * cfg.score_shift))
        label = f"score {least} {'+' if sign > 0 else '-'}{cfg.score_shift:g}"
        runs.append((label, decide(s, confidences, weights, gi, cfg)))
    flips = [
        SensitivityFlip(perturbation=label, score=dec.score if dec.score is not None else 0.0, verdict=dec.verdict)
        for label, dec in runs
        if dec.verdict is not base
    ]
    return Sensitivity(runs=len(runs), flipped=len(flips), flips=flips)


def _is_stable_go(scores: dict[str, float], confidences: dict[str, float], weights: dict[str, float], gi: GateInputs, cfg: EngineConfig) -> bool:
    dec = decide(scores, confidences, weights, gi, cfg)
    if dec.verdict is not VerdictLabel.GO:
        return False
    return sensitivity(scores, confidences, weights, gi, cfg, VerdictLabel.GO).flipped == 0


def what_would_make_go(
    scores: dict[str, float],
    confidences: dict[str, float],
    weights: dict[str, float],
    gi: GateInputs,
    cfg: EngineConfig,
    limit: int = 3,
) -> list[WhatIfChange]:
    """Smallest score changes that give a stable GO (or at least a GO).

    Searches one dimension at a time in steps of ``whatif.step``, then pairs.
    Smaller total change wins; a stable GO beats an unstable one of the same size.
    """
    step = cfg.whatif_step
    max_steps = int(round(cfg.whatif_max_delta / step))
    found: list[tuple[float, int, WhatIfChange]] = []

    base_is_go = decide(scores, confidences, weights, gi, cfg).verdict is VerdictLabel.GO
    for d in DIMENSIONS:
        first_unstable: tuple[float, int, WhatIfChange] | None = None
        got_stable = False
        for k in range(1, max_steps + 1):
            new = scores[d.value] + k * step
            if new > 5.0 + EPS:
                break
            trial = {**scores, d.value: new}
            dec = decide(trial, confidences, weights, gi, cfg)
            if dec.verdict is not VerdictLabel.GO:
                continue
            stable = _is_stable_go(trial, confidences, weights, gi, cfg)
            change = WhatIfChange(
                change=f"Raise {d.value} from {scores[d.value]:.1f} to {new:.1f}",
                dimension=d, from_score=scores[d.value], to_score=new,
                new_score=dec.score or 0.0, new_verdict=dec.verdict, stable=stable,
            )
            if stable:
                found.append((k * step, 0, change))
                got_stable = True
                break
            if first_unstable is None:
                first_unstable = (k * step, 1, change)
        # An unstable GO only counts as a change when the idea is not GO already.
        if not got_stable and first_unstable is not None and not base_is_go:
            found.append(first_unstable)

    if not found:
        for a, b in combinations(DIMENSIONS, 2):
            for k in range(1, 4):
                trial = {**scores}
                trial[a.value] = min(5.0, scores[a.value] + k * step)
                trial[b.value] = min(5.0, scores[b.value] + k * step)
                dec = decide(trial, confidences, weights, gi, cfg)
                if dec.verdict is VerdictLabel.GO:
                    stable = _is_stable_go(trial, confidences, weights, gi, cfg)
                    found.append((
                        2 * k * step, 0 if stable else 1,
                        WhatIfChange(
                            change=(f"Raise {a.value} to {trial[a.value]:.1f} and "
                                    f"{b.value} to {trial[b.value]:.1f}"),
                            dimension=a, from_score=scores[a.value], to_score=trial[a.value],
                            new_score=dec.score or 0.0, new_verdict=dec.verdict, stable=stable,
                        ),
                    ))
                    break

    found.sort(key=lambda item: (item[1], item[0], -weights[item[2].dimension.value] if item[2].dimension else 0, item[2].change))
    out: list[WhatIfChange] = []
    seen: set[str] = set()
    for _, _, change in found:
        if change.change not in seen:
            seen.add(change.change)
            out.append(change)
    return out[:limit]


def gate_fixes(decision: Decision, gi: GateInputs, cfg: EngineConfig) -> list[WhatIfChange]:
    """For a verdict decided by a gate, the change that would get past it."""
    fixes: list[WhatIfChange] = []
    if decision.gates.get("evidence") == "fail":
        fixes.append(WhatIfChange(
            change="Collect evidence: " + " and ".join(decision.missing or ["more sources"]),
            new_score=0.0, new_verdict=VerdictLabel.INSUFFICIENT_EVIDENCE))
    elif decision.gates.get("feasibility") == "fail":
        cut = gi.est_effort_hours - gi.available_hours * cfg.max_effort_ratio
        fixes.append(WhatIfChange(
            change=f"Cut scope by about {cut:.0f} h (or add team hours) so the build fits {gi.available_hours:.0f} h",
            dimension=Dimension.FEASIBILITY, new_score=0.0, new_verdict=VerdictLabel.PIVOT))
    elif decision.gates.get("risk") == "fail":
        fixes.append(WhatIfChange(
            change="Remove the blocker: " + "; ".join(gi.risk_blockers),
            dimension=Dimension.RISK, new_score=0.0, new_verdict=VerdictLabel.PIVOT))
    elif decision.gates.get("duplicate") == "fail":
        fixes.append(WhatIfChange(
            change=f"Differentiate from '{gi.duplicate_of}' until differentiation reaches "
                   f"{cfg.duplicate_min_differentiation:.0f}",
            dimension=Dimension.DIFFERENTIATION, to_score=cfg.duplicate_min_differentiation,
            new_score=0.0, new_verdict=VerdictLabel.PIVOT))
    return fixes


def evaluate(
    scores: list[DimensionScore],
    profile: StudentProfile,
    gi: GateInputs,
    cfg: EngineConfig,
    *,
    weights_override: dict[str, float] | None = None,
    idea_id: str | None = None,
    version: int = 1,
    run_id: str | None = None,
    rubric_set: str = "",
) -> Verdict:
    by_dim = {s.dimension.value: s for s in scores}
    score_map: dict[str, float | None] = {
        d.value: (None if (s := by_dim.get(d.value)) is None or s.abstained else s.score) for d in DIMENSIONS
    }
    conf_map = {d.value: (by_dim[d.value].confidence if d.value in by_dim else 0.0) for d in DIMENSIONS}
    weights = weights_for(profile, cfg, weights_override)

    decision = decide(score_map, conf_map, weights, gi, cfg)
    stability = Stability.STABLE
    sens = Sensitivity()
    whatif: list[WhatIfChange] = []
    complete = all(v is not None for v in score_map.values())
    if decision.score is not None and complete and decision.verdict is not VerdictLabel.INSUFFICIENT_EVIDENCE:
        full = {k: float(v) for k, v in score_map.items() if v is not None}
        sens = sensitivity(full, conf_map, weights, gi, cfg, decision.verdict)
        if sens.flipped:
            stability = Stability.BORDERLINE
        if decision.verdict is not VerdictLabel.GO or stability is Stability.BORDERLINE:
            whatif = what_would_make_go(full, conf_map, weights, gi, cfg)
    elif decision.decided_by_gate:
        whatif = gate_fixes(decision, gi, cfg)

    confidence = overall_confidence(conf_map, gi.n_sources, cfg)
    reasons = list(decision.reasons)
    if stability is Stability.BORDERLINE:
        reasons.append(f"{decision.verdict.value}, BORDERLINE: {sens.flipped} of {sens.runs} sensitivity runs flip it")
    return Verdict(
        idea_id=idea_id,
        version=version,
        run_id=run_id,
        verdict=decision.verdict,
        stability=stability,
        score=decision.score,
        confidence=confidence,
        gates=decision.gates,  # type: ignore[arg-type]
        gate_notes=decision.gate_notes,
        weights=weights,
        thresholds=cfg.thresholds,
        scores=[by_dim[d.value] for d in DIMENSIONS if d.value in by_dim],
        weakest_dimension=Dimension(decision.weakest) if decision.weakest else None,
        what_would_make_go=whatif,
        sensitivity=sens,
        reasons=reasons,
        missing=decision.missing,
        versions={
            "engine": cfg.engine_version,
            "engine_config": cfg.config_hash,
            "rubrics": rubric_set,
            "profile_weights": "override" if weights_override else f"{cfg.weights_version}:{profile.goal.value}",
            "profile": str(profile.version),
        },
        gate_inputs=gi,
        profile=profile,
    )


def apply_objections(scores: list[DimensionScore], objections: list[Objection], cfg: EngineConfig) -> list[DimensionScore]:
    """Each accepted objection lowers its score by 0.5 (max 1.0 per dimension) and confidence by 0.1."""
    out = [s.model_copy(deep=True) for s in scores]
    by_dim = {s.dimension: s for s in out}
    dropped: dict[Dimension, float] = {}
    for obj in objections:
        if not obj.accepted:
            continue
        target = by_dim.get(obj.dimension)
        if target is None or target.score is None:
            continue
        room = cfg.challenge_max_drop - dropped.get(obj.dimension, 0.0)
        delta = min(cfg.challenge_step, max(0.0, room))
        new_score = max(0.0, target.score - delta)
        applied = target.score - new_score
        dropped[obj.dimension] = dropped.get(obj.dimension, 0.0) + applied
        new_conf = max(0.0, target.confidence - cfg.challenge_conf_step)
        target.adjustments.append(ScoreAdjustment(
            reason=obj.text[:300], delta_score=-round(applied, 3),
            delta_confidence=-round(target.confidence - new_conf, 3), objection_id=obj.objection_id,
        ))
        target.score = round(new_score, 3)
        target.confidence = round(new_conf, 3)
    return out
