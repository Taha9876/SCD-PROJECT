import pytest
from fastapi.testclient import TestClient

from ideagate_common.http import register_app, unregister_all


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'app.db').as_posix()}")
    monkeypatch.setenv("JWT_SECRET", "test-secret-that-is-long-enough")
    monkeypatch.delenv("REDIS_URL", raising=False)
    from profile_svc.db import get_engine

    get_engine.cache_clear()
    from gateway import security
    from gateway.main import app
    from profile_svc.main import app as profile_app

    security.LIMITER._memory.clear()
    with TestClient(profile_app):
        register_app("profile", profile_app)
        yield TestClient(app)
    unregister_all()
    get_engine.cache_clear()


def auth(client, email="s@example.com"):
    r = client.post("/auth/register", json={"email": email, "password": "long-password"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_register_login_and_profile_round_trip(client):
    headers = auth(client)
    assert client.post("/auth/login", json={"email": "s@example.com", "password": "long-password"}).status_code == 200
    assert client.post("/auth/login", json={"email": "s@example.com", "password": "wrong-password"}).status_code == 401
    profile = client.get("/profile", headers=headers).json()
    profile.update(skills=["python"], hours_per_week=15, team_size=2, goal="startup")
    saved = client.put("/profile", json=profile, headers=headers).json()
    assert saved["version"] == 2 and saved["goal"] == "startup"


def test_endpoints_require_login(client):
    assert client.get("/profile").status_code == 401
    assert client.get("/profile", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    assert client.post("/discover", json={}).status_code == 401


def test_input_validation(client):
    assert client.post("/auth/register", json={"email": "not-an-email", "password": "long-password"}).status_code == 422
    assert client.post("/auth/register", json={"email": "a@b.co", "password": "short"}).status_code == 422
    headers = auth(client, "v@example.com")
    assert client.post("/validate", json={"idea": {"title": "x"}}, headers=headers).status_code == 422
    bad_profile = {"hours_per_week": 500}
    assert client.put("/profile", json=bad_profile, headers=headers).status_code == 422


def test_auth_rate_limit(client):
    codes = [client.post("/auth/login", json={"email": "z@example.com", "password": "long-password"}).status_code
             for _ in range(12)]
    assert 429 in codes


def test_ideas_are_private_to_their_owner(client):
    a = auth(client, "a@example.com")
    b = auth(client, "b@example.com")
    from ideagate_common.http import ServiceClient  # noqa: F401 - in-process profile service
    uid_a = client.get("/profile", headers=a).json()["user_id"]
    import asyncio

    from ideagate_common.http import ServiceClient as SC

    created = asyncio.run(SC("profile").post("/ideas", json={"user_id": uid_a, "idea": {"title": "Private idea"}}))
    assert client.get(f"/ideas/{created['idea_id']}", headers=a).status_code == 200
    assert client.get(f"/ideas/{created['idea_id']}", headers=b).status_code == 404
