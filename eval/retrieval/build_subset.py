"""Build the committed retrieval subset and its baseline (run locally on the full KB).

    python eval/retrieval/build_subset.py

Subset = every card in the judged pools plus 1,500 random distractor cards,
exported as the raw items that produced them (all sources of each card, so
merged cards keep the same ids). The CI gate rebuilds a KB from this file and
must stay at or above eval/retrieval/baseline.json.
"""

from __future__ import annotations

import gzip
import json
import random
import sys
from pathlib import Path

from sqlalchemy import select

HERE = Path(__file__).parent


def main() -> int:
    from ideagate_common.kbdb import Card, CardSource, RawItem, session_factory

    pool = json.loads((HERE / "pool.json").read_text(encoding="utf-8"))
    wanted = {c["card_id"] for items in pool.values() for c in items}
    with session_factory()() as session:
        all_ids = sorted(cid for (cid,) in session.execute(select(Card.id)))
        rng = random.Random(42)
        wanted |= set(rng.sample([c for c in all_ids if c not in wanted], 1500))
        raw_ids = {r for (r,) in session.execute(select(CardSource.raw_id).where(CardSource.card_id.in_(wanted))) if r}
        rows = session.scalars(select(RawItem).where(RawItem.id.in_(raw_ids)).order_by(RawItem.id)).all()
        out = HERE / "subset_raw.jsonl.gz"
        with gzip.open(out, "wt", encoding="utf-8") as fh:
            for raw in rows:
                fh.write(json.dumps({"id": raw.id, "source": raw.source, "external_id": raw.external_id, "url": raw.url,
                                     "payload": raw.payload, "payload_hash": raw.payload_hash,
                                     "fetched_at": raw.fetched_at.isoformat()}, sort_keys=True) + "\n")
    print(f"{len(rows)} raw items for {len(wanted)} cards -> {out}")
    work = Path(".local/retrieval-subset")  # not a temp dir: Windows keeps SQLite files locked
    work.mkdir(parents=True, exist_ok=True)
    (work / "kb.db").unlink(missing_ok=True)
    metrics = gate_metrics(out, work)
    (HERE / "baseline.json").write_text(json.dumps(metrics, indent=1), encoding="utf-8")
    print(json.dumps(metrics))
    return 0


def gate_metrics(subset: Path, tmp: Path) -> dict[str, float]:
    """Build a KB from the subset in ``tmp`` and score hybrid + rerank on the queries."""
    import os

    os.environ["KB_DATABASE_URL"] = f"sqlite:///{(tmp / 'kb.db').as_posix()}"
    from ideagate_common.kbdb import init_db, session_factory
    from ingestion.pipeline import ingest
    from ingestion.snapshot import import_raw
    from kb.index import KBIndex

    sys.path.insert(0, str(HERE))
    from evaluate import evaluate, load_queries

    init_db()
    factory = session_factory()
    import_raw(factory, subset)
    ingest(factory)
    with factory() as session:
        index = KBIndex.build(session)
    result = evaluate(index, load_queries(), {"hybrid+rerank": ("hybrid", True)})["hybrid+rerank"]
    return {k: result[k] for k in ("recall@5", "recall@10", "mrr", "ndcg@10")}


if __name__ == "__main__":
    sys.exit(main())
