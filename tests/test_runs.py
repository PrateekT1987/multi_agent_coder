"""Durable run queue, checkpoint resumption, cancellation and recovery."""

import asyncio
import time

from langgraph.graph import END, START, StateGraph

from app.core.config import settings
from app.graph.state import CodingState
from app.runs.checkpoint import SqliteCheckpointSaver
from app.runs.store import RunStore
from app.runs.worker import RunService, initial_state


def _wait_terminal(store: RunStore, run_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = store.get_run(run_id)
        if run and run["status"] in {"done", "failed", "cancelled", "timeout", "error"}:
            return run
        time.sleep(0.02)
    raise AssertionError(f"run {run_id} did not finish in {timeout}s")


def _wait_event(store: RunStore, run_id: str, timeout: float = 5.0) -> list[dict]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        events = [payload for _, payload in store.list_events(run_id)]
        if events:
            return events
        time.sleep(0.02)
    raise AssertionError(f"run {run_id} emitted no events")


def test_checkpoint_resumes_after_restart(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "run_timeout", 60)
    monkeypatch.setattr(settings, "run_worker_poll_interval", 0.05)
    monkeypatch.setattr(settings, "max_concurrent_runs", 1)
    monkeypatch.setattr(settings, "run_recover_on_startup", True)

    store_path = tmp_path / "runs.sqlite3"
    ckpt_path = tmp_path / "checkpoints.sqlite3"
    calls: list[str] = []
    fail = {"second": True}

    def first(state):
        calls.append("first")
        return {**state, "status": "coding", "iteration": 1, "logs": ["first done"]}

    def second(state):
        calls.append("second")
        if fail["second"]:
            raise RuntimeError("simulated crash mid-run")
        return {
            **state,
            "status": "done",
            "tests_passed": True,
            "iteration": 2,
            "logs": [*(state.get("logs") or []), "second done"],
        }

    builder = StateGraph(CodingState)
    builder.add_node("first", first)
    builder.add_node("second", second)
    builder.add_edge(START, "first")
    builder.add_edge("first", "second")
    builder.add_edge("second", END)

    saver = SqliteCheckpointSaver(ckpt_path)
    graph = builder.compile(checkpointer=saver)

    store = RunStore(store_path)
    run = store.create_run("build demo", "demo")
    claimed = store.claim_next_queued(worker_id="dead-worker")
    assert claimed and claimed["status"] == "running"
    cfg = {"configurable": {"thread_id": run["run_id"]}}

    async def crash_first_attempt():
        try:
            await graph.ainvoke(initial_state("build demo", "demo"), cfg)
        except RuntimeError:
            pass

    asyncio.run(crash_first_attempt())
    assert calls == ["first", "second"]
    assert store.get_run(run["run_id"])["status"] == "running"

    # A brand-new service simulates a restarted process: recovery requeues the
    # interrupted row and the graph resumes after `first` without re-running it.
    calls.clear()
    fail["second"] = False
    service = RunService(
        store=RunStore(store_path),
        checkpointer=SqliteCheckpointSaver(ckpt_path),
        graph_factory=lambda: graph,
    )
    try:
        service.start()
        finished = _wait_terminal(service.store, run["run_id"])
    finally:
        service.stop()
    assert finished["status"] == "done"
    assert finished["tests_passed"] is True
    assert calls.count("first") == 0, "completed node must not run again"
    assert calls.count("second") == 1
    events = [payload for _, payload in service.store.list_events(run["run_id"])]
    assert events[-1]["node"] == "done"
    assert events[-1]["status"] == "done"
    assert any(e["node"] == "second" for e in events)


def test_cancel_running_run_is_persisted_and_stops_graph(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "run_timeout", 60)
    monkeypatch.setattr(settings, "run_worker_poll_interval", 0.05)
    monkeypatch.setattr(settings, "max_concurrent_runs", 1)

    class SlowGraph:
        async def astream(self, state, config=None):
            yield {"planner": {**state, "status": "planning", "iteration": 0}}
            await asyncio.sleep(30)
            yield {"tester": {**state, "status": "done", "tests_passed": True, "iteration": 1}}

    service = RunService(
        store=RunStore(tmp_path / "runs.sqlite3"),
        checkpointer=SqliteCheckpointSaver(tmp_path / "checkpoints.sqlite3"),
        graph_factory=SlowGraph,
    )
    try:
        run = service.submit("long task", "demo", request_id="req-123")
        _wait_event(service.store, run["run_id"])
        cancelled = service.cancel(run["run_id"])
        assert cancelled and cancelled["cancel_requested"] is True
        finished = _wait_terminal(service.store, run["run_id"])
        assert finished["status"] == "cancelled"
        events = [payload for _, payload in service.store.list_events(run["run_id"])]
        assert events[-1]["node"] == "done"
        assert events[-1]["status"] == "cancelled"
        assert any(e.get("cancelled") for e in events)
    finally:
        service.stop()


def test_cancel_queued_run_finishes_immediately_with_done_event(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    service = RunService(
        store=store,
        checkpointer=SqliteCheckpointSaver(tmp_path / "checkpoints.sqlite3"),
        graph_factory=object,
    )
    run = store.create_run("queued", "demo")
    cancelled = service.cancel(run["run_id"])
    assert cancelled["status"] == "cancelled"
    events = [payload for _, payload in store.list_events(run["run_id"])]
    assert [e["node"] for e in events] == ["error", "done"]
    assert events[-1]["status"] == "cancelled"


def test_interrupted_cancel_requested_run_recovers_as_cancelled(monkeypatch, tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run = store.create_run("task", "demo")
    store.claim_next_queued()
    store.request_cancel(run["run_id"])
    assert store.get_run(run["run_id"])["status"] == "running"

    recovered = store.recover_interrupted()
    assert recovered[0]["status"] == "cancelled"
    assert store.get_run(run["run_id"])["status"] == "cancelled"


def test_worker_timeout_persists_terminal_events(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "run_timeout", 0.05)
    monkeypatch.setattr(settings, "run_worker_poll_interval", 0.05)

    class SlowGraph:
        async def astream(self, state, config=None):
            yield {"planner": {**state, "status": "planning"}}
            await asyncio.sleep(30)

    service = RunService(
        store=RunStore(tmp_path / "runs.sqlite3"),
        checkpointer=SqliteCheckpointSaver(tmp_path / "checkpoints.sqlite3"),
        graph_factory=SlowGraph,
    )
    try:
        run = service.submit("slow", "demo")
        finished = _wait_terminal(service.store, run["run_id"])
        assert finished["status"] == "timeout"
        events = [payload for _, payload in service.store.list_events(run["run_id"])]
        assert any(e["node"] == "error" and "wall-clock" in e["error"] for e in events)
        assert events[-1]["node"] == "done"
        assert events[-1]["status"] == "timeout"
    finally:
        service.stop()
