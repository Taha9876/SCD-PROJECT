"""End-to-end smoke test through the public gateway (Jenkins runs it after every deploy).

    python scripts/smoke_test.py http://ideagate.local/api     # through the ingress
    python scripts/smoke_test.py http://127.0.0.1:8000         # local dev

Registers a throw-away user, sets a profile, validates one idea without
questions or deep search, and checks the verdict card. Exit code 1 on any
failure, so the pipeline stops and nothing is promoted.
"""

from __future__ import annotations

import json
import sys
import time
import uuid

import httpx

IDEA = {
    "title": "Offline invoice tracker for freelancers",
    "one_liner": "Track unpaid invoices offline and send polite payment reminders automatically",
    "problem": "Freelancers lose track of unpaid invoices and chase late payments by hand",
    "customer": "freelancers",
    "core_features": ["Offline invoice list", "Automatic payment reminders", "CSV export"],
}


def main(base: str, timeout: float = 180) -> int:
    c = httpx.Client(base_url=base.rstrip("/"), timeout=30)
    assert c.get("/health").json()["status"] == "ok", "gateway not healthy"
    email = f"smoke-{uuid.uuid4().hex[:8]}@example.com"
    token = c.post("/auth/register", json={"email": email, "password": "smoke-test-password"}).json()["access_token"]
    c.headers["Authorization"] = f"Bearer {token}"
    profile = c.get("/profile").json()
    profile.update(skills=["python", "react"], hours_per_week=10, weeks_available=12, team_size=2, goal="portfolio")
    assert c.put("/profile", json=profile).status_code == 200
    run_id = c.post("/validate", json={"idea": IDEA, "ask_questions": False, "deep_search": False}).json()["run_id"]
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = c.get(f"/runs/{run_id}").json()
        if run["status"] in {"done", "failed"} and run["state"] == "finished":
            break
        time.sleep(1)
    else:
        print("smoke: run did not finish in time", file=sys.stderr)
        return 1
    if run["status"] != "done":
        print(f"smoke: run failed: {run['error']}", file=sys.stderr)
        return 1
    v = run["result"]["verdict"]
    assert v["verdict"] in {"GO", "PIVOT", "NO-GO", "INSUFFICIENT_EVIDENCE"}
    assert len(v["scores"]) == 6 and set(v["gates"]) == {"evidence", "feasibility", "risk", "duplicate"}
    print(json.dumps({"smoke": "ok", "run_id": run_id, "verdict": v["verdict"], "stability": v["stability"],
                      "score": v["score"], "seconds": run["result"].get("seconds")}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"))
