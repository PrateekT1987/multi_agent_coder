"""Structured JSON logs, correlation IDs and Prometheus metrics."""

import json
import logging

from fastapi.testclient import TestClient

from app.api import main as api
from app.api import security
from app.core import observability
from app.core.config import settings
from app.tools import file_tools


class FakeGraph:
    async def astream(self, state, config=None):
        yield {"planner": {**state, "status": "planning", "iteration": 0}}
        yield {"tester": {**state, "status": "done", "tests_passed": True, "iteration": 1}}


def test_json_formatter_includes_correlation_ids_and_safe_extras():
    record = logging.LogRecord("test.logger", logging.INFO, __file__, 1, "run_finished", (), None)
    record.status = "done"
    record.secret = object()
    with observability.bind_request_id("req-1"), observability.bind_run_id("run-1"):
        line = observability.JsonFormatter().format(record)
    payload = json.loads(line)
    assert payload["request_id"] == "req-1"
    assert payload["run_id"] == "run-1"
    assert payload["status"] == "done"
    assert payload["message"] == "run_finished"
    assert payload["level"] == "INFO"


def test_metrics_render_contains_counters_and_histograms():
    metrics = observability.Metrics(buckets=(0.1, 1.0))
    metrics.inc("demo_total", labels={"result": "ok"})
    metrics.set_gauge("demo_gauge", 3)
    metrics.observe("demo_duration_seconds", 0.05, labels={"path": "/x"})
    text = metrics.render()
    assert 'demo_total{result="ok"} 1' in text
    assert "# TYPE demo_total counter" in text
    assert "demo_gauge 3" in text
    assert 'demo_duration_seconds_bucket{le="0.1",path="/x"} 1' in text
    assert 'demo_duration_seconds_bucket{le="+Inf",path="/x"} 1' in text


def test_http_correlation_header_and_metrics_endpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())
    monkeypatch.setattr(settings, "workspace_dir", tmp_path)
    monkeypatch.setattr(settings, "api_keys", "k")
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
    try:
        with TestClient(api.app) as client:
            r = client.get("/health", headers={"X-Request-ID": "req-correlation"})
            assert r.status_code == 200
            assert r.headers["X-Request-ID"] == "req-correlation"
            run = client.post(
                "/run/sync",
                json={"task": "x", "project_name": "demo"},
                headers={"X-API-Key": "k"},
            )
            assert run.status_code == 200
            metrics = client.get("/metrics")
            assert metrics.status_code == 200
            assert "text/plain" in metrics.headers["content-type"]
            assert "http_requests_total" in metrics.text
            assert "runs_finished_total" in metrics.text
            assert "http_request_duration_seconds" in metrics.text
    finally:
        api.reset_run_service()
        builder.reset_graph()
