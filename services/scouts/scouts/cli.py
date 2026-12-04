"""Scheduled scouting (CronJob):  python -m scouts.cli --source hn|github|yc|all"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from ideagate_common.app import configure_logging
from ideagate_common.tracing import SINK

from .runner import run_many
from .sources import SOURCES


def main() -> int:
    parser = argparse.ArgumentParser(description="Run IdeaGate scouts once")
    parser.add_argument("--source", default="all", choices=[*SOURCES, "all"])
    parser.add_argument("--max-pages", type=int, default=None)
    args = parser.parse_args()
    configure_logging("scouts")
    names = list(SOURCES) if args.source == "all" else [args.source]

    async def go() -> list[dict]:
        reports = await run_many(names, mode="bulk", max_pages=args.max_pages)
        await SINK.drain()
        return reports

    reports = asyncio.run(go())
    for r in reports:
        r.pop("raw_ids", None)
    print(json.dumps(reports, indent=1))
    # Fail the Job only if every source failed; one source down is a degraded run, not a failed one.
    return 0 if any(r["ok"] for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
