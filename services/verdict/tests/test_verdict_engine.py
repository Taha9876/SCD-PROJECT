"""Unit tests for M11: every gate, every threshold edge, sensitivity and what-if."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from ideagate_common.schemas import (
    Dimension,
    DimensionScore,
    GateInputs,
    Objection,
    Stability,
    StudentProfile,
    VerdictLabel,
)
from verdict.engine import (
    EngineConfig,
    WeightsError,
    apply_objections,
    evaluate,
    overall_confidence,
    shift_weight,
    validate_weights,
    weighted_score,
)

ROOT = Path(__file__).resolve().parents[3]
# The rules from the ConfigMap source, with the description's starting
# thresholds (5.3), so these tests do not move when the thresholds are tuned.
CFG = replace(EngineConfig.from_dict(yaml.safe_load((ROOT / "config" / "verdict.yaml").read_text())),
              t_go=70.0, t_no=50.0, floor=1.5, min_confidence=0.5)

# Worked example from description 5.4 (portfolio weights 15/15/15/25/10/20).
EXAMPLE = {
    "demand_pain": 3.5, "competition": 2.0, "differentiation": 3.0,
    "feasibility": 4.0, "risk": 3.5, "learning": 4.5,
}
PORTFOLIO = StudentProfile(goal="portfolio", hours_per_week=10, weeks_available=12, team_size=2)
GOOD_GATES = GateInputs(n_sources=5, n_platforms=3, est_effort_hours=120, available_hours=240)


def make_scores(values: dict[str, float | None], conf: float = 0.8, low: str | None = "competition") -> list[DimensionScore]:
    out = []
    for dim, value in values.items():
        c = 0.6 if dim == low else conf
        out.append(DimensionScore(
            dimension=dim, score=value, confidence=c, abstained=value is None,
            evidence_ids=[] if value is None else [f"card_{dim}#c0"],
        ))
    return out


def run(values: dict[str, float | None], gates: GateInputs = GOOD_GATES, profile: StudentProfile = PORTFOLIO, **kw):
    return evaluate(make_scores(values, **kw), profile, gates, CFG)


# ---------------------------------------------------------------- weights


def test_presets_add_to_100():
    for weights in CFG.presets.values():
        assert sum(weights.values()) == pytest.approx(100)


def test_bad_weights_rejected():
    with pytest.raises(WeightsError):
        validate_weights({d.value: 10 for d in Dimension})
    with pytest.raises(WeightsError):
        validate_weights({"demand_pain": 100})


def test_weight_override_is_used_and_recorded():
    override = {"demand_pain": 50, "competition": 10, "differentiation": 10, "feasibility": 10, "risk": 10, "learning": 10}
    v = evaluate(make_scores(EXAMPLE), PORTFOLIO, GOOD_GATES, CFG, weights_override=override)
    assert v.weights == override
    assert v.versions["profile_weights"] == "override"


def test_shift_weight_keeps_total_and_proportions():
    w = CFG.presets["portfolio"]
    shifted = shift_weight(w, "feasibility", -0.2)
    assert sum(shifted.values()) == pytest.approx(100)
    assert shifted["feasibility"] == pytest.approx(20)
    assert shifted["demand_pain"] == pytest.approx(16)
    assert shifted["learning"] == pytest.approx(20 + 5 * 20 / 75)


# ---------------------------------------------------------------- worked example


def test_worked_example_score_and_borderline_go():
    v = run(EXAMPLE)
    assert v.score == pytest.approx(70.5)
    assert v.verdict is VerdictLabel.GO
    assert v.stability is Stability.BORDERLINE
    flips = {f.perturbation: f for f in v.sensitivity.flips}
    assert "weight feasibility -20%" in flips
    assert flips["weight feasibility -20%"].score == pytest.approx(69.87, abs=0.01)
    assert flips["weight feasibility -20%"].verdict is VerdictLabel.PIVOT


def test_worked_example_what_would_make_go():
    v = run(EXAMPLE)
    best = v.what_would_make_go[0]
    assert best.dimension is Dimension.COMPETITION
    assert best.to_score == pytest.approx(3.0)
    assert best.new_score == pytest.approx(73.5)
    assert best.stable is True
    v2 = run({**EXAMPLE, "competition": 3.0})
    assert v2.verdict is VerdictLabel.GO and v2.stability is Stability.STABLE
    # same weight change as step 2 of the example stays above 70 (about 73.1)
    w = shift_weight(CFG.presets["portfolio"], "feasibility", -0.2)
    assert weighted_score({**EXAMPLE, "competition": 3.0}, w) == pytest.approx(73.07, abs=0.01)


def test_sensitivity_runs_fourteen_perturbations():
    v = run(EXAMPLE)
    assert v.sensitivity.runs == 14  # 6 weights x 2 directions + least confident score x 2


def test_same_input_same_output():
    a = run(EXAMPLE).model_dump(mode="json")
    b = run(EXAMPLE).model_dump(mode="json")
    assert a == b


# ---------------------------------------------------------------- gates


def test_evidence_gate_fails_on_sources():
    v = run(EXAMPLE, GOOD_GATES.model_copy(update={"n_sources": 2}))
    assert v.verdict is VerdictLabel.INSUFFICIENT_EVIDENCE
    assert v.gates["evidence"] == "fail"
    assert any("source" in m for m in v.missing)


def test_evidence_gate_fails_on_platforms():
    v = run(EXAMPLE, GOOD_GATES.model_copy(update={"n_platforms": 1}))
    assert v.verdict is VerdictLabel.INSUFFICIENT_EVIDENCE
    assert any("platform" in m for m in v.missing)


def test_evidence_gate_passes_at_exact_minimum():
    v = run(EXAMPLE, GOOD_GATES.model_copy(update={"n_sources": 3, "n_platforms": 2}))
    assert v.gates["evidence"] == "pass"


def test_feasibility_gate_fails_and_states_hours_gap():
    v = run(EXAMPLE, GOOD_GATES.model_copy(update={"est_effort_hours": 300, "available_hours": 240}))
    assert v.verdict is VerdictLabel.NO_GO
    assert v.gates["feasibility"] == "fail"
    assert "short by 60 h" in v.gate_notes["feasibility"]
    assert v.what_would_make_go and "Cut scope" in v.what_would_make_go[0].change


def test_feasibility_gate_passes_when_effort_equals_hours():
    v = run(EXAMPLE, GOOD_GATES.model_copy(update={"est_effort_hours": 240, "available_hours": 240}))
    assert v.gates["feasibility"] == "pass"


def test_same_idea_differs_by_student_hours():
    big = GOOD_GATES.model_copy(update={"est_effort_hours": 150, "available_hours": 200})
    solo = GOOD_GATES.model_copy(update={"est_effort_hours": 150, "available_hours": 20})
    assert run(EXAMPLE, big).verdict is not VerdictLabel.NO_GO
    assert run(EXAMPLE, solo).verdict is VerdictLabel.NO_GO


def test_risk_gate_names_the_blocker():
    v = run(EXAMPLE, GOOD_GATES.model_copy(update={"risk_blockers": ["gives medical diagnoses"]}))
    assert v.verdict is VerdictLabel.NO_GO
    assert v.gates["risk"] == "fail"
    assert "medical diagnoses" in v.gate_notes["risk"]


def test_duplicate_gate_names_the_product():
    gates = GOOD_GATES.model_copy(update={"duplicate_of": "Notion", "duplicate_similarity": 0.93})
    v = run({**EXAMPLE, "differentiation": 2.5}, gates)
    assert v.verdict is VerdictLabel.NO_GO
    assert "Notion" in v.gate_notes["duplicate"]


def test_duplicate_gate_allows_differentiation_of_three():
    gates = GOOD_GATES.model_copy(update={"duplicate_of": "Notion", "duplicate_similarity": 0.93})
    v = run({**EXAMPLE, "differentiation": 3.0}, gates)
    assert v.gates["duplicate"] == "pass"


def test_gates_run_in_order_evidence_first():
    gates = GateInputs(n_sources=1, n_platforms=1, est_effort_hours=999, available_hours=10, risk_blockers=["x"])
    v = run(EXAMPLE, gates)
    assert v.verdict is VerdictLabel.INSUFFICIENT_EVIDENCE
    assert v.gates["feasibility"] == "skipped"


# ---------------------------------------------------------------- thresholds


def scores_for(target: float) -> dict[str, float]:
    # all dimensions equal: score = value * 20
    return {d.value: target / 20 for d in Dimension}


@pytest.mark.parametrize(
    ("score", "label"),
    [(70.0, VerdictLabel.GO), (69.9, VerdictLabel.PIVOT), (50.0, VerdictLabel.PIVOT), (49.9, VerdictLabel.NO_GO)],
)
def test_threshold_edges(score, label):
    v = run(scores_for(score))
    assert v.score == pytest.approx(score)
    assert v.verdict is label


def test_floor_breach_gives_pivot_naming_dimension():
    values = {**scores_for(90), "risk": 1.4}
    v = run(values, low=None)
    assert v.score >= 70
    assert v.verdict is VerdictLabel.PIVOT
    assert v.weakest_dimension is Dimension.RISK


def test_floor_exactly_met_is_not_a_breach():
    values = {"demand_pain": 5, "competition": 5, "differentiation": 5, "feasibility": 5, "risk": 1.5, "learning": 5}
    v = run(values, low=None)
    assert v.verdict is VerdictLabel.GO


def test_floor_ignores_learning():
    values = {**scores_for(95), "learning": 0.5}
    v = run(values, low=None)
    assert v.verdict is VerdictLabel.GO


def test_floor_breach_below_t_no_is_no_go():
    values = {**scores_for(40), "risk": 1.0}
    assert run(values).verdict is VerdictLabel.NO_GO


# ---------------------------------------------------------------- confidence and abstention


def test_confidence_formula():
    conf = {d.value: 0.6 for d in Dimension}
    assert overall_confidence(conf, 5, CFG) == pytest.approx(0.7 * 0.6 + 0.3)
    assert overall_confidence(conf, 2, CFG) == pytest.approx(0.7 * 0.6 + 0.3 * 0.4)


def test_low_confidence_abstains():
    v = evaluate(make_scores(EXAMPLE, conf=0.3, low=None), PORTFOLIO, GOOD_GATES.model_copy(update={"n_sources": 3}), CFG)
    assert v.verdict is VerdictLabel.INSUFFICIENT_EVIDENCE
    assert "confidence" in v.reasons[0].lower()


def test_confidence_edge_exactly_half_is_enough():
    # 0.7 * c + 0.3 * 1 = 0.5  ->  c = 2/7
    v = evaluate(make_scores(EXAMPLE, conf=2 / 7, low=None), PORTFOLIO, GOOD_GATES, CFG)
    assert v.verdict is not VerdictLabel.INSUFFICIENT_EVIDENCE


def test_abstained_dimension_gives_insufficient_evidence_and_says_what_is_missing():
    v = run({**EXAMPLE, "demand_pain": None})
    assert v.verdict is VerdictLabel.INSUFFICIENT_EVIDENCE
    assert "evidence for demand_pain" in v.missing


# ---------------------------------------------------------------- sensitivity and what-if


def test_clear_go_is_stable():
    v = run(scores_for(90))
    assert v.verdict is VerdictLabel.GO
    assert v.stability is Stability.STABLE
    assert v.sensitivity.flipped == 0
    assert v.what_would_make_go == []


def test_pivot_gets_a_what_if_that_reaches_go():
    v = run(scores_for(60))
    assert v.verdict is VerdictLabel.PIVOT
    assert v.what_would_make_go
    assert all(c.new_verdict is VerdictLabel.GO for c in v.what_would_make_go)


def test_what_if_prefers_heavier_dimension_for_same_change():
    # course project: feasibility weight 35 moves the score most per point
    v = evaluate(make_scores(scores_for(66), low=None), StudentProfile(goal="course_project"), GOOD_GATES, CFG)
    assert v.what_would_make_go[0].dimension is Dimension.FEASIBILITY


# ---------------------------------------------------------------- challenge


def test_objections_lower_score_by_half_capped_at_one():
    scores = make_scores(EXAMPLE)
    objs = [
        Objection(objection_id=f"o{i}", dimension="demand_pain", text="weak", evidence_ids=["a#c0"], accepted=True)
        for i in range(3)
    ]
    objs.append(Objection(objection_id="o9", dimension="risk", text="unsupported", accepted=False))
    out = {s.dimension.value: s for s in apply_objections(scores, objs, CFG)}
    assert out["demand_pain"].score == pytest.approx(2.5)  # 3.5 - 1.0 cap
    assert out["demand_pain"].confidence == pytest.approx(0.5)  # 0.8 - 3 x 0.1
    assert len(out["demand_pain"].adjustments) == 3
    assert out["risk"].score == pytest.approx(3.5)  # rejected objection changes nothing
