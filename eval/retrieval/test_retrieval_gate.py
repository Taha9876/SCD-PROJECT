"""Retrieval quality gate (CI, every pull request).

Rebuilds a knowledge base from the committed subset with the real ONNX
embedder and reranker, then fails if hybrid + rerank falls below the stored
baseline on the hand-written queries.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

HERE = Path(__file__).parent
TOLERANCE = 0.02


@pytest.mark.retrieval
def test_retrieval_does_not_drop_below_baseline(tmp_path, monkeypatch):
    from ideagate_common.embedder import get_embedder, get_reranker, model_dir

    if model_dir() is None:
        pytest.skip("ONNX models not present (run scripts/fetch_models.py)")
    monkeypatch.delenv("EMBEDDER", raising=False)
    monkeypatch.delenv("RERANKER", raising=False)
    get_embedder.cache_clear()
    get_reranker.cache_clear()
    import sys

    sys.path.insert(0, str(HERE))
    from build_subset import gate_metrics

    metrics = gate_metrics(HERE / "subset_raw.jsonl.gz", tmp_path)
    baseline = json.loads((HERE / "baseline.json").read_text(encoding="utf-8"))
    print("retrieval gate:", metrics, "baseline:", baseline)
    for key in ("recall@5", "mrr", "ndcg@10"):
        assert metrics[key] >= baseline[key] - TOLERANCE, f"{key} {metrics[key]:.3f} < baseline {baseline[key]:.3f}"
