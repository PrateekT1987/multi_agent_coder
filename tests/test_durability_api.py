"""API durability surface: run ids, status/list/cancel endpoints, SSE replay."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from app.api import main as api
from app.api import security
from app.core.config import settings
from app.tools import file_tools

KEY = "test-key"
HEADERS = {"X-API-Key": KEY}


class FakeGraph:
    async def astream(self, state, config=None):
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
    monkeypatch.setattr(api, "get_graph", lambda: FakeGraph())
    yield TestClient(api.app)
    api.reset_run_service()
    builder.reset_graph()


def _wait_run(client: TestClient, run_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = client.get(f"/runs/{run_id}", headers=HEADERS)
        assert r.status_code == 200
        body = r.json()
        if body["status"] in {"done", "failed", "cancelled", "timeout", "error"}:
            return body
        time.sleep(0.03)
    raise AssertionError("run did not finish")


def test_sync_run_returns_run_and_request_ids_and_is_queryable(client):
    r = client.post(
        "/run/sync",
        json={"task": "build x", "project_name": "demo"},
        headers={**HEADERS, "X-Request-ID": "req-abc"},
    )
    assert r.status_code == 200
    run_id = r.headers["X-Run-Id"]
    assert r.headers["X-Request-ID"] == "req-abc"
    body = r.json()
    assert body["run_id"] == run_id
    assert body["status"] == "done"
    assert body["tests_passed"] is True

    detail = client.get(f"/runs/{run_id}", headers=HEADERS)
    assert detail.status_code == 200
    data = detail.json()
    assert data["run_id"] == run_id
    assert data["request_id"] == "req-abc"
    assert data["status"] == "done"
    assert data["result"]["project_name"] == "demo"
    assert [e["node"] for e in data["events"]][-1] == "done"

    listed = client.get("/runs", headers=HEADERS)
    assert listed.status_code == 200
    assert any(run["run_id"] == run_id for run in listed.json()["runs"])


def test_sse_stream_replays_durable_events_with_run_id(client):
    r = client.post(
        "/run",
        json={"task": "build x", "project_name": "demo", "stream": True},
        headers=HEADERS,
    )
    assert r.status_code == 200
    assert r.headers["X-Run-Id"]
    events = [json.loads(line[len("data: ") :]) for line in r.text.splitlines() if line.startswith("data: ")]
    assert events[-1]["node"] == "done"
    assert events[-1]["status"] == "done"
    assert all(e.get("run_id") is not None for e in events)


def test_cancel_queued_run_endpoint_and_404(client):
    service = api.get_run_service()
    run = service.store.create_run("queued task", "demo")
    r = client.post(f"/runs/{run['run_id']}/cancel", headers=HEADERS)
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"
    assert client.get("/runs/nope", headers=HEADERS).status_code == 404
    assert client.post("/runs/nope/cancel", headers=HEADERS).status_code == 404
    assert client.get("/runs").status_code == 401
