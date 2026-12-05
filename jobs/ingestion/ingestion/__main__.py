"""Ingestion job entry point (Kubernetes CronJob and Job).

    python -m ingestion init-db
    python -m ingestion run [--source hackernews|github|ycombinator] [--limit N] [--reembed]
    python -m ingestion chunks          (resumable chunk + embed pass over all cards)
    python -m ingestion snapshot-import data/snapshot/raw_items.jsonl.gz
    python -m ingestion snapshot-export data/snapshot/raw_items.jsonl.gz
    python -m ingestion freshness [--notify]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from ideagate_common.app import configure_logging
from ideagate_common.http import ServiceClient, ServiceError, is_configured
from ideagate_common.kbdb import init_db, session_factory

from .freshness import freshness_report
from .pipeline import ingest
from .snapshot import export_raw, import_raw


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ingestion")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db")
    run = sub.add_parser("run")
    run.add_argument("--source")
    run.add_argument("--limit", type=int)
    run.add_argument("--reembed", action="store_true")
    run.add_argument("--reprocess", action="store_true",
                     help="re-apply the normalisation rules to already processed or dropped items")
    sub.add_parser("chunks", help="chunk and embed every card that is missing or changed (resumable)")
    imp = sub.add_parser("snapshot-import")
    imp.add_argument("path", type=Path)
    exp = sub.add_parser("snapshot-export")
    exp.add_argument("path", type=Path)
    fresh = sub.add_parser("freshness")
    fresh.add_argument("--notify", action="store_true", help="ask M7 to recompute niches and M13 for a drift report")
    args = parser.parse_args(argv)
    configure_logging("ingestion")

    init_db()
    factory = session_factory()
    if args.cmd == "init-db":
        print("ok")
    elif args.cmd == "run":
        if args.reprocess:
            from sqlalchemy import update

            from ideagate_common.kbdb import RawItem

            with factory() as session:
                q = update(RawItem).values(status="pending")
                if args.source:
                    q = q.where(RawItem.source == args.source)
                session.execute(q)
                session.commit()
        report = ingest(factory, source=args.source, limit=args.limit, reembed_all=args.reembed)
        print(json.dumps(report.as_dict(), indent=1, default=str))
    elif args.cmd == "chunks":
        from datetime import UTC, datetime

        from ideagate_common.embedder import get_embedder
        from ideagate_common.kbdb import get_meta, set_meta

        from .pipeline import build_chunks

        with factory() as session:
            n = build_chunks(session, None)
            set_meta(session, "index_version", f"{datetime.now(UTC):%Y%m%d%H%M%S}-rebuild")
            set_meta(session, "embedder", get_embedder().name)
            session.commit()
            print(json.dumps({"embedded": n, "index_version": get_meta(session, "index_version")}))
    elif args.cmd == "snapshot-import":
        print(json.dumps(import_raw(factory, args.path)))
    elif args.cmd == "snapshot-export":
        print(json.dumps({"exported": export_raw(factory, args.path)}))
    elif args.cmd == "freshness":
        with factory() as session:
            report = freshness_report(session)
        print(json.dumps(report, indent=1, default=str))
        if args.notify:
            asyncio.run(_notify(report))
    return 0


async def _notify(report: dict) -> None:
    for service, path, body in (("analyst", "/recompute", {}), ("agentops", "/drift/run", {"freshness": report})):
        if not is_configured(service):
            continue
        try:
            await ServiceClient(service, timeout=300, retries=1).post(path, json=body)
        except ServiceError as exc:
            print(f"warning: {service}{path} failed: {exc}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
