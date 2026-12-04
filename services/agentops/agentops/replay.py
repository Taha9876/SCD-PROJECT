"""Replay a stored run with its recorded tool results:

    python -m agentops.replay <run_id> --user <user_id>

Asks M3 to re-run the workflow with every module call answered from the trace
(no model calls, no network), then compares the new verdict with the old one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from ideagate_common.http import ServiceClient


async def main(run_id: str, user: str, wait: float) -> int:
    orch = ServiceClient("orchestrator", timeout=60)
    headers = {"X-User-Id": user}
    started = await orch.post(f"/runs/{run_id}/replay", headers=headers)
    new_id = started["run_id"]
    for _ in range(int(wait * 2)):
        run = await orch.get(f"/runs/{new_id}", headers=headers)
        if run["status"] in {"done", "failed"} and run["state"] == "finished":
            break
        await asyncio.sleep(0.5)
    original = await ServiceClient("agentops").get(f"/runs/{run_id}/trace")
    decisions = [r for r in original["records"] if r["kind"] == "decision" and r.get("tool") == "initial_verdict"]
    print(json.dumps({"replay_run": new_id, "status": run["status"], "recorded_calls": started["recorded_calls"],
                      "original_initial_verdict": decisions[0]["output"] if decisions else None,
                      "replayed_verdict": ((run.get("result") or {}).get("verdict") or {}).get("verdict")}, indent=1))
    return 0 if run["status"] == "done" else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("run_id")
    p.add_argument("--user", required=True)
    p.add_argument("--wait", type=float, default=60)
    a = p.parse_args()
    sys.exit(asyncio.run(main(a.run_id, a.user, a.wait)))
