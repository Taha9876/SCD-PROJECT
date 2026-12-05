"""Small load generator for resource measurement and the gateway autoscaler.

    python scripts/load.py http://ideagate.local/api --minutes 5 --users 8

Each simulated user logs in, reads its profile, lists niches and starts a
Validate run every ~20 s (cache hits after the first), polling run status.
"""

from __future__ import annotations

import argparse
import random
import threading
import time
import uuid

import httpx

IDEAS = [
    {"title": "Exam timetable clash checker", "one_liner": "Flags exam clashes and plans revision", "customer": "students"},
    {"title": "API rate-limit tracker", "one_liner": "Warns teams before they hit third-party API limits", "customer": "developers"},
    {"title": "Freelancer invoice tracker", "one_liner": "Tracks unpaid invoices and sends reminders", "customer": "freelancers"},
]


def user(base: str, until: float, stats: dict[str, int]) -> None:
    c = httpx.Client(base_url=base, timeout=30)
    tok = c.post("/auth/register", json={"email": f"load-{uuid.uuid4().hex[:8]}@example.com",
                                         "password": "load-test-password"}).json()["access_token"]
    c.headers["Authorization"] = f"Bearer {tok}"
    while time.time() < until:
        try:
            c.get("/profile")
            c.get("/niches")
            r = c.post("/validate", json={"idea": random.choice(IDEAS), "ask_questions": False, "deep_search": False})
            if r.status_code == 202:
                rid = r.json()["run_id"]
                for _ in range(60):
                    if c.get(f"/runs/{rid}").json()["status"] in {"done", "failed"}:
                        break
                    time.sleep(1)
            stats["ok"] += 1
        except httpx.HTTPError:
            stats["errors"] += 1
        time.sleep(random.uniform(5, 20))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("base")
    p.add_argument("--minutes", type=float, default=5)
    p.add_argument("--users", type=int, default=8)
    a = p.parse_args()
    until = time.time() + a.minutes * 60
    stats = {"ok": 0, "errors": 0}
    threads = [threading.Thread(target=user, args=(a.base.rstrip("/"), until, stats)) for _ in range(a.users)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print(stats)


if __name__ == "__main__":
    main()
