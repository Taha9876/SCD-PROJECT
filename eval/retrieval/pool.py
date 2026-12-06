"""Pool candidates for relevance judging: top 10 of every search mode per query.

    python eval/retrieval/pool.py            (needs KB_DATABASE_URL and the ONNX models)
Writes eval/retrieval/pool.json with name and summary for each candidate.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

from ideagate_common.kbdb import session_factory
from kb.index import KBIndex

HERE = Path(__file__).parent
MODES = [("keyword", False), ("vector", False), ("hybrid", False), ("hybrid", True)]


def main() -> int:
    queries = yaml.safe_load((HERE / "queries.yaml").read_text(encoding="utf-8"))["queries"]
    with session_factory()() as session:
        idx = KBIndex.build(session)
    pool: dict[str, list[dict[str, str]]] = {}
    for q in queries:
        seen: dict[str, dict[str, str]] = {}
        for mode, rerank in MODES:
            hits, _ = idx.search(q["query"], top_k=10, mode=mode, rerank=rerank)
            for h in hits:
                cid = idx.card_ids[h.idx]
                meta = idx.card_meta.get(cid, {})
                seen.setdefault(cid, {"card_id": cid, "name": meta.get("name", ""), "kind": idx.kinds[h.idx],
                                      "summary": (meta.get("summary") or "")[:110]})
        pool[q["id"]] = list(seen.values())
    (HERE / "pool.json").write_text(json.dumps(pool, indent=1), encoding="utf-8")
    print(sum(len(v) for v in pool.values()), "candidates")
    return 0


if __name__ == "__main__":
    sys.exit(main())
