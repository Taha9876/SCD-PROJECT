"""Drift report after each ingestion: freshness, niche coverage, verdict shift."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

LABELS = ["GO", "PIVOT", "NO-GO", "INSUFFICIENT_EVIDENCE"]


def psi(current: dict[str, int], previous: dict[str, int], eps: float = 0.5) -> float:
    """Population stability index between two verdict distributions (0 = identical, >0.2 = shifted)."""
    cur_total = sum(current.get(k, 0) for k in LABELS) + eps * len(LABELS)
    prev_total = sum(previous.get(k, 0) for k in LABELS) + eps * len(LABELS)
    value = 0.0
    for k in LABELS:
        c = (current.get(k, 0) + eps) / cur_total
        p = (previous.get(k, 0) + eps) / prev_total
        value += (c - p) * math.log(c / p)
    return round(value, 4)


def build_report(freshness: dict[str, Any], current: dict[str, int], previous: dict[str, int],
                 last: dict[str, Any] | None, window_days: int) -> dict[str, Any]:
    alerts = []
    for source, info in (freshness.get("sources") or {}).items():
        if info.get("stale"):
            alerts.append(f"source {source} has not been refreshed for {info['hours_since_fetch']} h")
    shift = psi(current, previous)
    if sum(current.values()) >= 5 and sum(previous.values()) >= 5 and shift > 0.2:
        alerts.append(f"verdict distribution shifted (PSI {shift:.2f} > 0.20)")
    niches = freshness.get("niches", 0)
    prev_niches = (last or {}).get("coverage", {}).get("niches")
    if prev_niches and niches and abs(niches - prev_niches) / prev_niches > 0.25:
        alerts.append(f"niche count moved from {prev_niches} to {niches}")
    prev_cards = (last or {}).get("cards")
    cards = freshness.get("cards", 0)
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "index_version": freshness.get("index_version"),
        "cards": cards,
        "cards_change": None if prev_cards is None else cards - prev_cards,
        "freshness": freshness.get("sources", {}),
        "coverage": {"niches": niches, **(freshness.get("niche_coverage") or {}),
                     "cards_on_multiple_platforms": freshness.get("cards_on_multiple_platforms")},
        "verdicts": {"window_days": window_days, "current": current, "previous": previous, "psi": shift},
        "alerts": alerts,
        "status": "attention" if alerts else "ok",
    }


def windows(days: int) -> tuple[tuple[datetime, datetime], tuple[datetime, datetime]]:
    now = datetime.now(UTC)
    return (now - timedelta(days=days), now), (now - timedelta(days=2 * days), now - timedelta(days=days))


def save(report: dict[str, Any], folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"drift-{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    path.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    return path


def latest(folder: Path) -> dict[str, Any] | None:
    files = sorted(folder.glob("drift-*.json"))
    return json.loads(files[-1].read_text(encoding="utf-8")) if files else None
