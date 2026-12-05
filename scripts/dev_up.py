"""Run IdeaGate modules locally without Docker (development only).

    python scripts/dev_up.py                 # every module
    python scripts/dev_up.py tools kb        # just these
    python scripts/dev_up.py --env           # print the environment it uses
    python scripts/dev_up.py --exec scouts -m scouts.cli --source all
                                             # run a module's command with its environment

Each module runs as its own uvicorn process on its own port, with SQLite
instead of Postgres and an in-memory cache instead of Redis. Logs go to
.local/logs/<module>.log. The deployment target is Kubernetes; this is the
quick inner loop (docker-compose.yml is the container-based one).
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"

# module -> (folder, python package, port)
SERVICES: dict[str, tuple[str, str, int]] = {
    "gateway": ("services/gateway", "gateway", 8000),
    "profile": ("services/profile", "profile_svc", 8002),
    "orchestrator": ("services/orchestrator", "orchestrator", 8003),
    "scouts": ("services/scouts", "scouts", 8004),
    "tools": ("services/tools", "toollayer", 8005),
    "kb": ("services/kb", "kb", 8006),
    "analyst": ("services/analyst", "analyst", 8007),
    "ideation": ("services/ideation", "ideation", 8008),
    "validators": ("services/validators", "validators", 8009),
    "scorer": ("services/scorer", "scorer", 8010),
    "verdict": ("services/verdict", "verdict", 8011),
    "critic": ("services/critic", "critic", 8012),
    "agentops": ("services/agentops", "agentops", 8013),
}
# Jobs are not servers but get the same environment through --exec.
JOBS: dict[str, str] = {"ingestion": "jobs/ingestion", "evaluation": "jobs/evaluation", "finetune": "jobs/finetune"}
EXTRA_PATHS = {
    "kb": ["jobs/ingestion"], "analyst": ["jobs/ingestion"], "agentops": ["jobs/evaluation"],
    "ingestion": [], "evaluation": ["services/verdict"], "finetune": ["services/scorer"],
}


def base_env() -> dict[str, str]:
    LOCAL.mkdir(exist_ok=True)
    env = {
        "KB_DATABASE_URL": f"sqlite:///{(LOCAL / 'kb.db').as_posix()}",
        "DATABASE_URL": f"sqlite:///{(LOCAL / 'app.db').as_posix()}",
        "FETCH_CACHE_DIR": str(LOCAL / "fetch-cache"),
        "TRACE_DIR": str(LOCAL / "traces"),
        "EVAL_RESULTS_DIR": str(ROOT / "eval" / "results"),
        "EMBEDDER_DIR": str(ROOT / "models"),
        "TRACE_STDOUT": "false",
        "LOG_LEVEL": "INFO",
        "JWT_SECRET": os.environ.get("JWT_SECRET", "dev-only-secret-change-me"),
        "LLM_PROVIDER": os.environ.get("LLM_PROVIDER", "offline"),
        "CORS_ORIGINS": "http://127.0.0.1:5173,http://localhost:5173",
    }
    for name, (_, _, port) in SERVICES.items():
        env[f"{name.upper()}_URL"] = f"http://127.0.0.1:{port}"
    return env


def module_env(name: str) -> dict[str, str]:
    folder = SERVICES[name][0] if name in SERVICES else JOBS[name]
    paths = [str(ROOT / "libs" / "common"), str(ROOT / folder)] + [str(ROOT / p) for p in EXTRA_PATHS.get(name, [])]
    env = {**os.environ, **base_env(), "PYTHONPATH": os.pathsep.join(paths), "SERVICE_NAME": name}
    return env


def wait_ready(name: str, timeout: float = 120) -> bool:
    port = SERVICES[name][2]
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/ready", timeout=2) as resp:
                if resp.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    return False


def main(argv: list[str]) -> int:
    if argv[:1] == ["--exec"] and len(argv) >= 2:
        return subprocess.call([sys.executable, *argv[2:]], cwd=ROOT, env=module_env(argv[1]))
    if "--env" in argv:
        for k, v in sorted(base_env().items()):
            print(f"{k}={v}")
        return 0
    wanted = [a for a in argv if not a.startswith("-")] or list(SERVICES)
    (LOCAL / "logs").mkdir(parents=True, exist_ok=True)
    procs: dict[str, subprocess.Popen[bytes]] = {}
    for name in wanted:
        folder, package, port = SERVICES[name]
        if not (ROOT / folder / package / "main.py").exists():
            print(f"skip {name}: not built yet")
            continue
        log = open(LOCAL / "logs" / f"{name}.log", "ab")  # noqa: SIM115 - closed with the process
        procs[name] = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", f"{package}.main:app", "--host", "127.0.0.1", "--port", str(port),
             "--no-access-log"],
            cwd=ROOT, env=module_env(name), stdout=log, stderr=subprocess.STDOUT,
        )
        print(f"start {name:13s} http://127.0.0.1:{port}")
    bad = [n for n in procs if not wait_ready(n)]
    print("ready" if not bad else f"NOT ready: {bad} (see .local/logs)", flush=True)

    def stop(*_: object) -> None:
        for p in procs.values():
            p.terminate()
        sys.exit(0)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    while True:
        for name, p in procs.items():
            if p.poll() is not None:
                print(f"{name} exited with {p.returncode}; see .local/logs/{name}.log", flush=True)
                stop()
        time.sleep(1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
