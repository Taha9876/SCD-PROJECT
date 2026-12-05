"""Evaluation job (Kubernetes Job and Jenkins nightly).

    python -m evaluation run   --base-url http://gateway:8000 [--set eval/labelled/ideas.yaml] [--baseline eval/baseline.json]
    python -m evaluation tune  [--report eval/results/evaluation_latest.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ideagate_common import settings

from .harness import compare_with_baseline, run
from .tune import tune


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="evaluation")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--base-url", default=settings.env("GATEWAY_URL", "http://gateway:8000"))
    r.add_argument("--set", type=Path, default=Path("eval/labelled/ideas.yaml"))
    r.add_argument("--out", type=Path, default=Path(settings.env("EVAL_RESULTS_DIR", "eval/results") or "eval/results"))
    r.add_argument("--baseline", type=Path)
    r.add_argument("--limit", type=int)
    t = sub.add_parser("tune")
    t.add_argument("--report", type=Path, default=Path("eval/results/evaluation_latest.json"))
    t.add_argument("--out", type=Path, default=Path("eval/results/tuning.json"))
    args = p.parse_args(argv)
    if args.cmd == "run":
        report = run(args.set, args.base_url, args.out, args.limit)
        print(json.dumps({"summary": report["summary"], "behaviour": report["behaviour"], "errors": report["errors"]}, indent=1))
        if args.baseline:
            ok, msg = compare_with_baseline(report, args.baseline)
            print(("PASS " if ok else "FAIL ") + msg)
            return 0 if ok else 1
        return 0
    result = tune(args.report)
    args.out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("before", "after")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
