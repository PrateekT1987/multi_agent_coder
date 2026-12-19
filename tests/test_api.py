"""API admission control, request caps, and terminal SSE/error semantics.

These tests never touch a real LLM, Docker, or the network: the graph is faked.
"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app.api import main as api
from app.api import security
from app.core.config import settings
from app.tools import file_tools

KEY = "test-key"
HEADERS = {"X-API-Key": KEY}


class FakeGraph:
    async def ainvoke(self, state):
        return {**state, "status": "done", "tests_passed": True, "iteration": 1}

    async def astream(self, state):
        yield {"planner": {**state, "status": "planning", "iteration": 0}}
        yield {"tester": {**state, "status": "done", "tests_passed": True, "iteration": 1}}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())
    monkeypatch.setattr(settings, "workspace_dir", tmp_path)
    monkeypatch.setattr(settings, "api_keys", KEY)
    monkeypatch.setattr(settings, "rate_limit_per_minute", 100)
    monkeypatch.setattr(settings, "max_concurrent_runs", 4)
    monkeypatch.setattr(settings, "run_timeout", 60)
    monkeypatch.setattr(settings, "run_db_path", tmp_path / "runs.sqlite3")
    monkeypatch.setattr(settings, "checkpoint_db_path", tmp_path / "checkpoints.sqlite3")
    monkeypatch.setattr(settings, "run_worker_poll_interval", 0.05)
    security.reset_rate_limiter()
    monkeypatch.setattr(security, "_active_runs", 0)
    api.reset_run_service()
    from app.graph import builder

    builder.reset_graph()
    yield TestClient(api.app)
    api.reset_run_service()
    builder.reset_graph()


@pytest.fixture
def fake_graph(monkeypatch):
    monkeypatch.setattr(api, "get_graph", lambda: FakeGraph())


async def _collect(project: str) -> list[dict]:
    chunks = [chunk async for chunk in api.event_streamer("task", project)]
    return [json.loads(chunk[6:]) for chunk in chunks if chunk.startswith("data: ")]


# --- authentication -------------------------------------------------------


def test_run_closed_when_no_keys_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "api_keys", "")
    r = client.post("/run/sync", json={"task": "x"})
    assert r.status_code == 503
    assert "API_KEYS" in r.json()["detail"]


def test_run_requires_valid_key(client):
    assert client.post("/run/sync", json={"task": "x"}).status_code == 401
    r = client.post("/run/sync", json={"task": "x"}, headers={"X-API-Key": "wrong"})
    assert r.status_code == 401


def test_projects_require_key(client):
    assert client.get("/projects").status_code == 401
    r = client.get("/projects", headers=HEADERS)
    assert r.status_code == 200
    assert r.json() == {"projects": []}


def test_health_stays_public_and_reports_auth_mode(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["auth"] == "enabled"


# --- closed-loop run path --------------------------------------------------


def test_run_sync_with_key(client, fake_graph):
    r = client.post("/run/sync", json={"task": "build x", "project_name": "demo"}, headers=HEADERS)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "done"
    assert body["tests_passed"] is True


# --- read endpoints --------------------------------------------------------


def test_missing_project_is_404_and_not_created(client, tmp_path):
    r = client.get("/projects/ghost", headers=HEADERS)
    assert r.status_code == 404
    assert not (tmp_path / "ghost").exists()


def test_project_response_does_not_leak_host_path(client, tmp_path):
    file_tools.write_file("demo", "src/main.py", "x")
    r = client.get("/projects/demo", headers=HEADERS)
    assert r.status_code == 200
    assert "src/main.py" in r.json()["files"]
    assert "path" not in r.json()
    assert str(tmp_path) not in r.text


# --- request caps ----------------------------------------------------------


def test_task_and_project_name_caps(client):
    assert client.post("/run/sync", json={"task": ""}, headers=HEADERS).status_code == 422
    assert client.post("/run/sync", json={"task": "x" * 4001}, headers=HEADERS).status_code == 422
    bad = client.post("/run/sync", json={"task": "x", "project_name": "../etc"}, headers=HEADERS)
    assert bad.status_code == 422


# --- quotas ----------------------------------------------------------------


def test_rate_limit(client, fake_graph, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_per_minute", 1)
    assert client.post("/run/sync", json={"task": "x"}, headers=HEADERS).status_code == 200
    r = client.post("/run/sync", json={"task": "x"}, headers=HEADERS)
    assert r.status_code == 429
    assert "Retry-After" in r.headers


def test_concurrency_cap(client, fake_graph, monkeypatch):
    monkeypatch.setattr(settings, "max_concurrent_runs", 0)
    r = client.post("/run/sync", json={"task": "x"}, headers=HEADERS)
    assert r.status_code == 429
    assert "concurrent" in r.json()["detail"].lower()


# --- SSE failure semantics -------------------------------------------------


def test_sse_error_event_and_terminal_status(monkeypatch, tmp_path):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())

    class BoomGraph:
        async def astream(self, state):
            raise RuntimeError("boom")
            yield  # pragma: no cover

    monkeypatch.setattr(api, "get_graph", lambda: BoomGraph())
    events = asyncio.run(_collect("demo"))

    assert events[0]["node"] == "error"
    assert "boom" in events[0]["error"]
    assert events[-1]["node"] == "done"
    assert events[-1]["status"] == "error"


def test_run_timeout_emits_error(monkeypatch, tmp_path):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())
    monkeypatch.setattr(settings, "run_timeout", 0)

    class SlowGraph:
        async def astream(self, state):
            yield {"planner": {"status": "planning"}}

    monkeypatch.setattr(api, "get_graph", lambda: SlowGraph())
    events = asyncio.run(_collect("demo"))

    assert any(e["node"] == "error" and "wall-clock" in e["error"] for e in events)
    assert events[-1]["node"] == "done"
    assert events[-1]["status"] == "timeout"
