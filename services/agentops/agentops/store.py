"""Trace storage: one JSON-lines file per run on a volume, plus an in-memory summary index."""

from __future__ import annotations

import json
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

from ideagate_common import settings


class TraceStore:
    def __init__(self, folder: str | None = None) -> None:
        self.folder = Path(folder or settings.env("TRACE_DIR", "/data/traces") or "/data/traces")
        self.folder.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.summaries: dict[str, dict[str, Any]] = {}
        self._load()

    def _path(self, run_id: str) -> Path:
        safe = "".join(ch for ch in run_id if ch.isalnum() or ch in "_-")[:80]
        return self.folder / f"{safe}.jsonl"

    def _meta_path(self, run_id: str) -> Path:
        return self._path(run_id).with_suffix(".meta.json")

    def _load(self) -> None:
        for path in sorted(self.folder.glob("*.jsonl")):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self._summarise(json.loads(line))

    def _summarise(self, rec: dict[str, Any]) -> None:
        s = self.summaries.setdefault(rec["run_id"], {
            "run_id": rec["run_id"], "steps": 0, "cost_usd": 0.0, "tokens": 0, "errors": 0, "llm_calls": 0,
            "tool_calls": 0, "decisions": 0, "first_ts": rec.get("ts"), "last_ts": rec.get("ts"),
            "agents": defaultdict(lambda: {"steps": 0, "latency_ms": 0.0, "cost_usd": 0.0}),
            "cache_hits": 0, "fallbacks": 0,
        })
        s["steps"] += 1
        s["cost_usd"] += float(rec.get("cost_usd") or 0)
        s["tokens"] += int(rec.get("tokens_in") or 0) + int(rec.get("tokens_out") or 0)
        s["errors"] += 1 if rec.get("error") else 0
        s["cache_hits"] += 1 if rec.get("cache_hit") else 0
        kind = rec.get("kind")
        s["llm_calls"] += kind == "llm_call"
        s["tool_calls"] += kind == "tool_call"
        s["decisions"] += kind == "decision"
        if kind == "llm_call" and rec.get("error"):
            s["fallbacks"] += 1
        s["last_ts"] = max(str(s["last_ts"]), str(rec.get("ts")))
        a = s["agents"][rec.get("agent", "?")]
        a["steps"] += 1
        a["latency_ms"] += float(rec.get("latency_ms") or 0)
        a["cost_usd"] += float(rec.get("cost_usd") or 0)

    def append(self, records: list[dict[str, Any]]) -> int:
        by_run: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for rec in records:
            by_run[rec["run_id"]].append(rec)
        with self._lock:
            for run_id, recs in by_run.items():
                with open(self._path(run_id), "a", encoding="utf-8") as fh:
                    for rec in recs:
                        fh.write(json.dumps(rec, default=str) + "\n")
                        self._summarise(rec)
        return len(records)

    def records(self, run_id: str) -> list[dict[str, Any]]:
        path = self._path(run_id)
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def set_meta(self, run_id: str, meta: dict[str, Any]) -> None:
        self._meta_path(run_id).write_text(json.dumps(meta, default=str), encoding="utf-8")

    def meta(self, run_id: str) -> dict[str, Any] | None:
        path = self._meta_path(run_id)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def summary(self, run_id: str) -> dict[str, Any] | None:
        s = self.summaries.get(run_id)
        if s is None:
            return None
        out = dict(s)
        out["agents"] = {k: {**v, "latency_ms": round(v["latency_ms"], 1), "cost_usd": round(v["cost_usd"], 6)}
                         for k, v in s["agents"].items()}
        out["cost_usd"] = round(s["cost_usd"], 6)
        meta = self.meta(run_id)
        out["kind"] = (meta or {}).get("kind")
        return out
