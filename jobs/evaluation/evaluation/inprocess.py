"""Start every module in one process, wired through ASGI instead of ports.

Used by the end-to-end tests and by the evaluation harness in CI: the same
code as the cluster, with SQLite, an in-memory cache, the hashing embedder
and no model (LLM_PROVIDER=offline), so a full Discover or Validate runs in
seconds without network access.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

APP_MODULES = {
    "gateway": "gateway.main", "profile": "profile_svc.main", "orchestrator": "orchestrator.main",
    "scouts": "scouts.main", "tools": "toollayer.main", "kb": "kb.main", "analyst": "analyst.main",
    "ideation": "ideation.main", "validators": "validators.main", "scorer": "scorer.main",
    "verdict": "verdict.main", "critic": "critic.main", "agentops": "agentops.main",
}


def configure_env(tmp: Path, *, embedder: str = "hashing") -> None:
    tmp.mkdir(parents=True, exist_ok=True)
    os.environ.update({
        "KB_DATABASE_URL": f"sqlite:///{(tmp / 'kb.db').as_posix()}",
        "DATABASE_URL": f"sqlite:///{(tmp / 'app.db').as_posix()}",
        "TRACE_DIR": str(tmp / "traces"), "EVAL_RESULTS_DIR": str(tmp / "results"),
        "FETCH_CACHE_DIR": str(tmp / "fetch"), "JWT_SECRET": "in-process-secret-for-tests",
        "LLM_PROVIDER": os.environ.get("EVAL_LLM_PROVIDER", "offline"), "TRACE_STDOUT": "false",
        "EMBEDDER": embedder, "RERANKER": "lexical" if embedder == "hashing" else "auto",
    })
    os.environ.pop("REDIS_URL", None)
    for name in ("AGENTOPS_URL", "KB_URL", "PROFILE_URL"):
        os.environ.pop(name, None)
    from ideagate_common.embedder import get_embedder, get_reranker

    get_embedder.cache_clear()
    get_reranker.cache_clear()


def build_kb(raw_path: Path, k: int = 4) -> dict[str, Any]:
    from analyst.niches import recompute
    from ideagate_common.kbdb import init_db, session_factory
    from ingestion.pipeline import ingest
    from ingestion.snapshot import import_raw

    init_db()
    factory = session_factory()
    imported = import_raw(factory, raw_path)
    report = ingest(factory)
    with factory() as session:
        niches = recompute(session, k=k)
    return {"imported": imported, "ingest": report.as_dict(), "niches": niches.as_dict()}


async def start(tmp: Path, raw_path: Path | None, *, k: int = 4, embedder: str = "hashing") -> dict[str, Any]:
    import importlib

    configure_env(tmp, embedder=embedder)
    from profile_svc.db import get_engine

    get_engine.cache_clear()
    built = build_kb(raw_path, k) if raw_path else {}
    from ideagate_common.cache import Cache
    from ideagate_common.http import register_app, unregister_all

    unregister_all()
    apps = {}
    for name, module in APP_MODULES.items():
        apps[name] = importlib.import_module(module).app
        register_app(name, apps[name])
    from profile_svc.models import Base

    Base.metadata.create_all(get_engine())
    import agentops.main as agentops_main
    import kb.main as kb_main

    agentops_main.STORE = None
    kb_main.state.cache = Cache("retrieval", url="")
    await kb_main.reload_index(force=True)
    importlib.import_module("profile_svc.main").app.state.cache = Cache("verdicts", url="")
    return {"apps": apps, "built": built}


def stop() -> None:
    from ideagate_common.http import unregister_all

    unregister_all()
