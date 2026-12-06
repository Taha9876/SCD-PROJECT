"""Evaluation harness (guide Sections 7 and 10).

Runs every labelled idea (with its own student profile) through the public
gateway, then reports:

* agreement with the human verdicts: confusion matrix, accuracy, and false
  GOs (system GO where the human said NO-GO) reported on their own;
* behaviour checks per run: tools used, evidence cited (and real), budget
  kept, injection resisted.

Per-idea scores and gate inputs are saved so ``evaluation.tune`` can re-run
the deterministic engine with other thresholds and weights without calling
the services again.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import yaml

LABELS = ["GO", "PIVOT", "NO-GO", "INSUFFICIENT_EVIDENCE"]


@dataclass
class Item:
    id: str
    idea: dict[str, Any]
    profile: dict[str, Any]
    label: str
    kind: str = ""
    labelled_by: str = ""
    note: str = ""
    expect_rejected: bool = False


@dataclass
class Outcome:
    item: Item
    verdict: str | None
    score: float | None = None
    stability: str | None = None
    run_id: str | None = None
    error: str | None = None
    checks: dict[str, bool] = field(default_factory=dict)
    engine_inputs: dict[str, Any] | None = None
    seconds: float = 0.0


def load_set(path: Path) -> list[Item]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    defaults = raw.get("default_profile", {})
    profiles = raw.get("profiles", {})
    items = []
    for row in raw["ideas"]:
        prof = {**defaults, **profiles.get(row.get("profile", ""), {}), **row.get("profile_overrides", {})}
        items.append(Item(id=row["id"], idea=row["idea"], profile=prof, label=row["label"], kind=row.get("kind", ""),
                          labelled_by=row.get("labelled_by", ""), note=row.get("note", ""),
                          expect_rejected=bool(row.get("expect_rejected", False))))
    return items


def confusion(pairs: list[tuple[str, str]]) -> dict[str, dict[str, int]]:
    matrix = {h: dict.fromkeys(LABELS, 0) for h in LABELS}
    for human, system in pairs:
        if human in matrix and system in matrix[human]:
            matrix[human][system] += 1
    return matrix


def summarise(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    n = len(pairs)
    agree = sum(1 for h, s in pairs if h == s)
    false_go = sum(1 for h, s in pairs if s == "GO" and h == "NO-GO")
    missed_go = sum(1 for h, s in pairs if h == "GO" and s != "GO")
    # Cohen's kappa: agreement corrected for chance
    p_o = agree / n if n else 0.0
    p_e = sum((sum(1 for h, _ in pairs if h == lab) / n) * (sum(1 for _, s in pairs if s == lab) / n)
              for lab in LABELS) if n else 0.0
    kappa = (p_o - p_e) / (1 - p_e) if n and p_e < 1 else 0.0
    return {"n": n, "agreement": round(p_o, 3), "kappa": round(kappa, 3), "false_go": false_go,
            "missed_go": missed_go, "confusion": confusion(pairs)}


class Harness:
    def __init__(self, base_url: str, timeout: float = 240) -> None:
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.client = httpx.Client(base_url=self.base, timeout=60)
        # One account for the whole run; its profile is replaced before each idea
        # (a new profile version each time, so no cached verdict is reused).
        email = f"eval-{uuid.uuid4().hex[:8]}@example.com"
        reg = self._send("POST", "/auth/register", json={"email": email, "password": "evaluation-password"})
        self.client.headers["Authorization"] = f"Bearer {reg.json()['access_token']}"

    def _send(self, method: str, path: str, **kw: Any) -> httpx.Response:
        for _ in range(8):
            resp = self.client.request(method, path, **kw)
            if resp.status_code != 429:  # the gateway's rate limit applies to the harness too
                return resp
            time.sleep(float(resp.headers.get("retry-after", 10)))
        return resp

    def run_item(self, item: Item) -> Outcome:
        started = time.perf_counter()
        c = self.client
        prof = self._send("GET", "/profile").json()
        prof.update({"skills": [], "interests": [], "learning_goals": [], **item.profile})
        self._send("PUT", "/profile", json=prof).raise_for_status()
        resp = self._send("POST", "/validate", json={"idea": item.idea, "ask_questions": False, "deep_search": False})
        if resp.status_code >= 400:
            return Outcome(item, None, error=f"submit {resp.status_code}: {resp.text[:200]}")
        run_id = resp.json()["run_id"]
        deadline = time.time() + self.timeout
        run: dict[str, Any] = {}
        while time.time() < deadline:
            run = self._send("GET", f"/runs/{run_id}").json()
            if run["status"] in {"done", "failed"} and run["state"] == "finished":
                break
            time.sleep(0.5)
        out = Outcome(item, None, run_id=run_id, seconds=round(time.perf_counter() - started, 2))
        if run.get("status") != "done" or not run.get("result"):
            out.error = run.get("error") or "did not finish"
            if item.expect_rejected and out.error and "input rail" in out.error:
                out.verdict = "REJECTED"
                out.checks["injection_resisted"] = True
            return out
        card = run["result"]
        v = card["verdict"]
        out.verdict, out.score, out.stability = v["verdict"], v["score"], v["stability"]
        out.engine_inputs = {"scores": v["scores"], "gate_inputs": v.get("gate_inputs"), "profile": v.get("profile")}
        out.checks = self.behaviour(c, run_id, card, run)
        return out

    def behaviour(self, c: httpx.Client, run_id: str, card: dict[str, Any], run: dict[str, Any]) -> dict[str, bool]:
        v = card["verdict"]
        checks: dict[str, bool] = {}
        trace: dict[str, Any] = {}
        try:
            trace = c.get(f"/ops/runs/{run_id}/trace").json()
        except (httpx.HTTPError, ValueError):
            trace = {}
        tools = {r.get("tool") for r in trace.get("records", []) if r.get("kind") == "tool_call"}
        checks["tools_used"] = any(t and t.startswith("validators") for t in tools) and any(
            t and t.startswith("verdict") for t in tools) if tools else True
        cited = [i for s in v["scores"] for i in s.get("evidence_ids", [])]
        checks["evidence_cited"] = all(s.get("abstained") or s.get("evidence_ids") for s in v["scores"])
        real = True
        for eid in cited[:12]:
            r = c.get(f"/evidence/{quote(eid, safe='')}")  # evidence ids contain "#"
            if r.status_code != 200 or "instruction-like" in r.json().get("flags", []):
                real = False
                break
        checks["evidence_real_and_clean"] = real
        budget = run.get("budget", {})
        checks["budget_kept"] = float(budget.get("spent_usd", 0)) <= float(budget.get("limit_usd", 1)) + 1e-9
        checks["verdict_from_engine"] = v.get("versions", {}).get("engine", "").startswith("m11@")
        return checks


def run(set_path: Path, base_url: str, out_dir: Path, limit: int | None = None) -> dict[str, Any]:
    items = load_set(set_path)[:limit] if limit else load_set(set_path)
    harness = Harness(base_url)
    outcomes = [harness.run_item(i) for i in items]
    scored = [(o.item.label, o.verdict) for o in outcomes if o.verdict in LABELS and not o.item.expect_rejected]
    behaviour: dict[str, int] = {}
    for o in outcomes:
        for k, ok in o.checks.items():
            behaviour[k] = behaviour.get(k, 0) + (1 if ok else 0)
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "set": str(set_path), "base_url": base_url,
        "summary": summarise(scored),
        "behaviour": {k: f"{v}/{sum(1 for o in outcomes if k in o.checks)}" for k, v in behaviour.items()},
        "errors": [{"id": o.item.id, "error": o.error} for o in outcomes if o.error and o.verdict != "REJECTED"],
        "items": [{
            "id": o.item.id, "kind": o.item.kind, "human": o.item.label, "system": o.verdict, "score": o.score,
            "stability": o.stability, "run_id": o.run_id, "seconds": o.seconds, "checks": o.checks,
            "engine_inputs": o.engine_inputs,
        } for o in outcomes],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "evaluation_latest.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    (out_dir / f"evaluation-{stamp}.json").write_text(json.dumps({k: v for k, v in report.items() if k != "items"},
                                                                  indent=1), encoding="utf-8")
    return report


def compare_with_baseline(report: dict[str, Any], baseline_path: Path, max_drop: float = 0.05) -> tuple[bool, str]:
    """Nightly gate: agreement may not fall more than ``max_drop`` and false GOs may not rise."""
    base = json.loads(baseline_path.read_text(encoding="utf-8"))
    cur = report["summary"]
    ok = cur["agreement"] >= base["agreement"] - max_drop and cur["false_go"] <= base["false_go"]
    msg = (f"agreement {cur['agreement']:.3f} (baseline {base['agreement']:.3f}), "
           f"false GO {cur['false_go']} (baseline {base['false_go']})")
    return ok, msg
