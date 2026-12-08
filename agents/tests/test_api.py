import pytest
from fastapi.testclient import TestClient

import tracker.api as api


@pytest.fixture
def client(tracker, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "secret")
    api._hits.clear()
    app = api.app
    app.router.lifespan_context = _lifespan_with(tracker)
    with TestClient(app) as c:
        yield c


def _lifespan_with(t):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app):
        app.state.tracker = t
        yield

    return lifespan


ADMIN = {"X-Admin-Token": "secret"}


def test_health_and_ask(client):
    assert client.get("/health").json()["papers"] == 3
    r = client.post("/ask", json={"question": "How do chiplet interconnects save energy?"}).json()
    assert r["citations"] and r["run"]["run_id"]
    s = client.get("/runs/summary").json()
    assert s["runs"] == 1 and "latency_p95_s" in s


def test_admin_only_endpoints(client):
    assert client.post("/digests", json={}).status_code == 401
    assert client.post("/digests", json={}, headers={"X-Admin-Token": "wrong"}).status_code == 401
    assert client.get("/runs").status_code == 401


def test_digest_review_flow_over_http(client):
    d = client.post("/digests", json={"topic": "AI"}, headers=ADMIN).json()
    assert d["status"] == "awaiting_review"
    assert client.get("/digests").json() == []
    done = client.post(f"/digests/{d['thread_id']}/review", json={"approved": True}, headers=ADMIN).json()
    assert done["status"] == "published" and len(client.get("/digests").json()) == 1
    assert client.post("/digests/nope/review", json={"approved": True}, headers=ADMIN).status_code == 404


def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(api, "ASK_PER_MINUTE", 2)
    codes = [client.post("/ask", json={"question": "hello there"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
