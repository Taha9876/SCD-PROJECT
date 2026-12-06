"""Retrieval quality on the hand-written queries: Recall@5, Recall@10, MRR, nDCG@10.

    python eval/retrieval/evaluate.py [--out eval/results/retrieval_latest.json]

Compares keyword only, vector only, hybrid (RRF) and hybrid + rerank on the
KB in KB_DATABASE_URL. The CI gate (test_retrieval_gate.py) runs the same
metrics on a committed subset of the knowledge base.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).parent
MODES = {"keyword": ("keyword", False), "vector": ("vector", False), "hybrid": ("hybrid", False),
         "hybrid+rerank": ("hybrid", True)}


def metrics_for(ranked: list[str], relevant: set[str]) -> dict[str, float]:
    def recall(k: int) -> float:
        return len(set(ranked[:k]) & relevant) / min(len(relevant), k) if relevant else 0.0

    rr = next((1 / (i + 1) for i, cid in enumerate(ranked) if cid in relevant), 0.0)
    dcg = sum(1 / math.log2(i + 2) for i, cid in enumerate(ranked[:10]) if cid in relevant)
    ideal = sum(1 / math.log2(i + 2) for i in range(min(len(relevant), 10)))
    return {"recall@5": recall(5), "recall@10": recall(10), "mrr": rr, "ndcg@10": dcg / ideal if ideal else 0.0}


def evaluate(index: Any, queries: list[dict[str, Any]], modes: dict[str, tuple[str, bool]] = MODES) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, (mode, rerank) in modes.items():
        per_query = []
        started = time.perf_counter()
        for q in queries:
            hits, _ = index.search(q["query"], top_k=10, mode=mode, rerank=rerank)
            ranked = [index.card_ids[h.idx] for h in hits]
            per_query.append({"id": q["id"], **metrics_for(ranked, set(q["relevant"]))})
        n = len(per_query)
        out[name] = {k: round(sum(p[k] for p in per_query) / n, 4) for k in ("recall@5", "recall@10", "mrr", "ndcg@10")}
        out[name]["ms_per_query"] = round((time.perf_counter() - started) * 1000 / n, 1)
        out[name]["per_query"] = per_query
    return out


def load_queries() -> list[dict[str, Any]]:
    return yaml.safe_load((HERE / "queries.yaml").read_text(encoding="utf-8"))["queries"]


def main() -> int:
    from ideagate_common.embedder import get_embedder, get_reranker
    from ideagate_common.kbdb import session_factory
    from kb.index import KBIndex

    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=Path("eval/results/retrieval_latest.json"))
    a = p.parse_args()
    with session_factory()() as session:
        index = KBIndex.build(session)
    result = {"index_version": index.version, "chunks": index.size, "embedder": get_embedder().name,
              "reranker": get_reranker().name, "queries": len(load_queries()), "modes": evaluate(index, load_queries())}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(f"{'mode':15s} {'R@5':>6s} {'R@10':>6s} {'MRR':>6s} {'nDCG':>6s} {'ms/q':>7s}")
    for name, m in result["modes"].items():
        print(f"{name:15s} {m['recall@5']:6.3f} {m['recall@10']:6.3f} {m['mrr']:6.3f} {m['ndcg@10']:6.3f} {m['ms_per_query']:7.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
