from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from verdict.main import app

client = TestClient(app)
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def starting_thresholds(tmp_path, monkeypatch):
    """Serve the description's starting thresholds (T_go 70) from a temporary ConfigMap."""
    cfg = yaml.safe_load((ROOT / "config" / "verdict.yaml").read_text())
    cfg["thresholds"] = {"T_go": 70, "T_no": 50, "floor": 1.5}
    (tmp_path / "verdict.yaml").write_text(yaml.safe_dump(cfg))
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))

EXAMPLE = {"demand_pain": 3.5, "competition": 2.0, "differentiation": 3.0, "feasibility": 4.0, "risk": 3.5, "learning": 4.5}


def body(**overrides):
    scores = [
        {"dimension": d, "score": s, "confidence": 0.6 if d == "competition" else 0.8, "evidence_ids": [f"c_{d}#c0"]}
        for d, s in EXAMPLE.items()
    ]
    payload = {
        "idea_id": "idea_5", "version": 1, "run_id": "run_1", "scores": scores,
        "profile": {"goal": "portfolio", "hours_per_week": 10, "weeks_available": 12, "team_size": 2},
        "gate_inputs": {"n_sources": 5, "n_platforms": 3, "est_effort_hours": 120, "available_hours": 240},
    }
    payload.update(overrides)
    return payload


def test_health_ready_metrics():
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/ready").status_code == 200
    assert "http_requests_total" in client.get("/metrics").text


def test_verdict_endpoint_matches_guide_shape():
    v = client.post("/verdict", json=body()).json()
    assert v["verdict"] == "GO" and v["stability"] == "BORDERLINE" and v["score"] == 70.5
    assert set(v["gates"]) == {"evidence", "feasibility", "risk", "duplicate"}
    assert v["thresholds"] == {"T_go": 70.0, "T_no": 50.0, "floor": 1.5}
    assert v["versions"]["engine"] == "m11@v1" and v["versions"]["rubrics"].startswith("r-")
    assert v["sensitivity"]["runs"] == 14


def test_whatif_endpoint_applies_change():
    r = client.post("/whatif", json={**body(), "score_changes": [{"dimension": "competition", "to_score": 3.0}]}).json()
    assert r["before"]["stability"] == "BORDERLINE"
    assert r["after"]["score"] == 73.5 and r["after"]["stability"] == "STABLE"


def test_preview_lists_variants():
    gates_small = {"n_sources": 5, "n_platforms": 3, "est_effort_hours": 400, "available_hours": 240}
    r = client.post("/preview", json={"variants": [body(), body(gate_inputs=gates_small)]}).json()
    assert [x["verdict"] for x in r["results"]] == ["GO", "NO-GO"]


def test_invalid_input_is_rejected():
    bad = body()
    bad["scores"][0]["score"] = 7
    assert client.post("/verdict", json=bad).status_code == 422
    assert client.post("/verdict", json=body(weights={"demand_pain": 100})).status_code == 422
