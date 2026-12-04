import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'app.db').as_posix()}")
    from profile_svc.db import get_engine

    get_engine.cache_clear()
    from profile_svc.main import app

    with TestClient(app) as c:
        yield c
    get_engine.cache_clear()


def test_register_login_and_profile_versioning(client):
    r = client.post("/users/register", json={"email": "Ali@Example.com", "password": "correct horse"})
    assert r.status_code == 201
    uid = r.json()["user_id"]
    assert client.post("/users/register", json={"email": "ali@example.com", "password": "correct horse"}).status_code == 409
    assert client.post("/users/verify", json={"email": "ali@example.com", "password": "wrong pass!"}).status_code == 401
    assert client.post("/users/verify", json={"email": "ali@example.com", "password": "correct horse"}).json()["user_id"] == uid
    p = client.get(f"/profiles/{uid}").json()
    assert p["version"] == 1
    p.update(skills=["Python", "react"], hours_per_week=12, goal="startup")
    p2 = client.put(f"/profiles/{uid}", json=p).json()
    assert p2["version"] == 2 and p2["skills"] == ["python", "react"]


def test_ideas_versions_and_verdicts(client):
    uid = client.post("/users/register", json={"email": "b@example.com", "password": "password1"}).json()["user_id"]
    created = client.post("/ideas", json={"user_id": uid, "idea": {"title": "Offline invoice tracker"}}).json()
    iid = created["idea_id"]
    v2 = client.post(f"/ideas/{iid}/versions", json={"idea": {"title": "Offline invoice tracker for designers"},
                                                      "note": "narrowed segment"}).json()
    assert v2["version"] == 2
    verdict = {"verdict": "GO", "score": 73.5, "confidence": 0.8, "run_id": "run_x", "version": 2}
    assert client.post("/verdicts", json={"idea_id": iid, "version": 2, "verdict": verdict}).status_code == 201
    detail = client.get(f"/ideas/{iid}").json()
    assert [v["version"] for v in detail["versions"]] == [1, 2]
    assert detail["versions"][1]["verdict"]["score"] == 73.5
    assert client.get("/verdicts/stats").json() == {"GO": 1}
    listing = client.get("/ideas", params={"user_id": uid}).json()
    assert listing[0]["versions"] == 2


def test_cache_key_depends_on_profile_and_rubric_versions(client):
    base = {"user_id": "u1", "idea": {"title": "x"}, "profile_version": 1, "rubric_version": "r-1",
            "engine_version": "e1", "index_version": "i1"}
    assert client.post("/cache/verdict/lookup", json=base).json()["hit"] is False
    client.post("/cache/verdict/store", json={**base, "verdict": {"verdict": "GO"}})
    assert client.post("/cache/verdict/lookup", json=base).json()["hit"] is True
    assert client.post("/cache/verdict/lookup", json={**base, "profile_version": 2}).json()["hit"] is False
    assert client.post("/cache/verdict/lookup", json={**base, "rubric_version": "r-2"}).json()["hit"] is False
    assert client.get("/cache/stats").json()["hits"] >= 1


def test_alembic_migration_creates_schema(tmp_path):
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{(tmp_path / 'mig.db').as_posix()}",
           "PYTHONPATH": os.pathsep.join([str(root), str(root.parents[1] / "libs" / "common")])}
    out = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=root, env=env,
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    import sqlite3

    tables = {r[0] for r in sqlite3.connect(tmp_path / "mig.db").execute("select name from sqlite_master where type='table'")}
    assert {"users", "profiles", "ideas", "idea_versions", "verdicts", "dimension_scores", "runs", "approvals",
            "traces_index", "conversations"} <= tables
