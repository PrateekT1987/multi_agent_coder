"""Durable run worker: SQLite job queue + LangGraph checkpoint resumption.

A dispatcher thread claims queued runs and executes each in its own thread with
its own asyncio loop. Runs survive API restarts: interrupted ``running`` rows
are requeued on startup and LangGraph resumes from the last checkpoint for the
same ``thread_id``. Cancellation is cooperative and persisted in SQLite, so a
``/cancel`` request works even when it lands on a different process.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from app.core.config import settings
from app.core.observability import (
    METRICS,
    bind_request_id,
    bind_run_id,
    current_request_id,
)
from app.runs.checkpoint import SqliteCheckpointSaver
from app.runs.store import TERMINAL_STATUSES, RunStore

logger = logging.getLogger(__name__)


def initial_state(task: str, project_name: str) -> dict[str, Any]:
    return {
        "task": task,
        "project_name": project_name,
        "plan": [],
        "architecture": "",
        "file_manifest": [],
        "context": "",
        "retrieved_docs": [],
        "files": {},
        "current_file": None,
        "fix_queue": [],
        "review_feedback": "",
        "review_passed": False,
        "test_results": "",
        "tests_passed": False,
        "iteration": 0,
        "fix_attempts": 0,
        "file_revises": {},
        "status": "planning",
        "messages": [],
        "logs": [],
    }


def _accepts_config(graph: Any) -> bool:
    try:
        params = inspect.signature(graph.astream).parameters
    except (TypeError, ValueError):
        return False
    if "config" in params:
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def _node_event_payload(node_name: str, node_state: dict[str, Any]) -> dict[str, Any]:
    current = node_state.get("current_file") or {}
    return {
        "node": node_name,
        "status": node_state.get("status"),
        "logs": (node_state.get("logs") or [])[-3:],
        "iteration": node_state.get("iteration"),
        "fix_attempts": node_state.get("fix_attempts"),
        "current_file": current.get("path"),
        "review": node_state.get("review_feedback"),
        "tests_passed": node_state.get("tests_passed"),
    }


def _done_event_payload(
    run: dict[str, Any], status: str, state: dict[str, Any], files: list[str]
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "node": "done",
        "status": status,
        "project": run["project_name"],
        "files": files,
        "tests_passed": bool(state.get("tests_passed")),
        "iteration": state.get("iteration"),
        "fix_attempts": state.get("fix_attempts"),
    }
    if run.get("request_id"):
        payload["request_id"] = run["request_id"]
    return payload


def _result_payload(
    run: dict[str, Any], status: str, state: dict[str, Any], files: list[str]
) -> dict[str, Any]:
    return {
        "run_id": run["run_id"],
        "request_id": run.get("request_id"),
        "project_name": run["project_name"],
        "status": status,
        "files": files,
        "logs": state.get("logs", []),
        "test_results": (state.get("test_results") or "")[:5000],
        "architecture": state.get("architecture"),
        "plan": state.get("plan", []),
        "fix_attempts": state.get("fix_attempts", 0),
        "tests_passed": bool(state.get("tests_passed")),
        "iteration": state.get("iteration"),
    }


class RunService:
    """Owns the durable store, checkpoints, dispatcher and active run threads."""

    def __init__(
        self,
        *,
        store: RunStore | None = None,
        checkpointer: SqliteCheckpointSaver | None = None,
        graph_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.store = store or RunStore(settings.run_db_path)
        self.checkpointer = checkpointer or SqliteCheckpointSaver(settings.checkpoint_db_path)
        self._graph_factory = graph_factory or self._default_graph
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._dispatcher: threading.Thread | None = None
        self._active: set[str] = set()
        self._threads: dict[str, threading.Thread] = {}

    def _default_graph(self) -> Any:
        from app.graph.builder import build_graph

        return build_graph(checkpointer=self.checkpointer)

    def start(self) -> None:
        with self._lock:
            if self._dispatcher is not None and self._dispatcher.is_alive():
                return
            self._stop.clear()
            if settings.run_recover_on_startup:
                recovered = self.store.recover_interrupted()
                for run in recovered:
                    logger.info(
                        "run_recovered",
                        extra={
                            "run_id": run.get("run_id"),
                            "request_id": run.get("request_id"),
                            "status": run.get("status"),
                        },
                    )
                    if run.get("status") == "cancelled":
                        self._append_terminal_events(run, "cancelled", {})
            self._dispatcher = threading.Thread(
                target=self._dispatch_loop, name="run-dispatcher", daemon=True
            )
            self._dispatcher.start()

    def stop(self, *, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        dispatcher = self._dispatcher
        if dispatcher is not None:
            dispatcher.join(timeout=timeout)
        self._dispatcher = None
        with self._lock:
            threads = list(self._threads.values())
        deadline = time.monotonic() + max(0.0, timeout)
        for thread in threads:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            thread.join(timeout=remaining)

    def refresh_metrics(self) -> None:
        counts = self.store.status_counts()
        for status in ("queued", "running", "done", "failed", "cancelled", "timeout", "error"):
            METRICS.set_gauge("runs_by_status", counts.get(status, 0), labels={"status": status})
        METRICS.set_gauge("runs_queued", counts.get("queued", 0))
        with self._lock:
            active = len(self._active)
        METRICS.set_gauge("runs_active", active)

    def submit(self, task: str, project_name: str, *, request_id: str | None = None) -> dict[str, Any]:
        self.start()
        run = self.store.create_run(
            task,
            project_name,
            request_id=request_id or current_request_id(),
        )
        METRICS.inc("runs_submitted_total")
        logger.info(
            "run_submitted",
            extra={
                "run_id": run["run_id"],
                "request_id": run.get("request_id"),
                "project": project_name,
            },
        )
        self.refresh_metrics()
        self._wake.set()
        return run

    def cancel(self, run_id: str) -> dict[str, Any] | None:
        before = self.store.get_run(run_id)
        if before is None:
            return None
        updated = self.store.request_cancel(run_id)
        if updated is None:
            return None
        if before["status"] == "queued" and updated["status"] == "cancelled":
            self._append_terminal_events(updated, "cancelled", {})
            logger.info("run_cancelled", extra={"run_id": run_id})
        self.refresh_metrics()
        self._wake.set()
        return self.store.get_run(run_id)

    def active_count(self) -> int:
        with self._lock:
            return len(self._active)

    def _dispatch_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._drain_queue()
            except Exception:
                logger.exception("run_dispatcher_error")
            try:
                self.refresh_metrics()
            except Exception:
                logger.exception("run_metrics_refresh_failed")
            self._wake.wait(max(0.05, settings.run_worker_poll_interval))
            self._wake.clear()
        self.refresh_metrics()

    def _drain_queue(self) -> None:
        max_workers = max(1, int(settings.max_concurrent_runs))
        while not self._stop.is_set():
            with self._lock:
                if len(self._active) >= max_workers:
                    return
            run = self.store.claim_next_queued()
            if run is None:
                return
            run_id = run["run_id"]
            thread = threading.Thread(
                target=self._run_thread,
                args=(run,),
                name=f"run-{run_id[:8]}",
                daemon=True,
            )
            with self._lock:
                self._active.add(run_id)
                self._threads[run_id] = thread
            thread.start()
            self.refresh_metrics()
        return

    def _run_thread(self, run: dict[str, Any]) -> None:
        run_id = run["run_id"]
        with bind_request_id(run.get("request_id")), bind_run_id(run_id):
            try:
                asyncio.run(self._execute(run))
            except Exception:
                logger.exception("run_worker_crashed", extra={"run_id": run_id})
                error = "Worker crashed while executing the run"
                self._record_terminal_failure(run, "error", {}, error=error)
            finally:
                with self._lock:
                    self._active.discard(run_id)
                    self._threads.pop(run_id, None)
                self.refresh_metrics()
                self._wake.set()

    async def _execute(self, run: dict[str, Any]) -> None:
        run_id = run["run_id"]
        project = run["project_name"]
        started = time.monotonic()
        deadline = started + max(0.0, float(settings.run_timeout))
        config = {"configurable": {"thread_id": run_id}}
        last_state: dict[str, Any] = {}
        outcome: str | None = None
        error_message: str | None = None
        stop_reason: str | None = None
        started_logged = time.monotonic()

        logger.info(
            "run_started",
            extra={"run_id": run_id, "request_id": run.get("request_id"), "project": project},
        )
        checkpoint = self.checkpointer.get_tuple(config)
        if checkpoint is not None:
            values = checkpoint.checkpoint.get("channel_values") or {}
            if isinstance(values, dict):
                last_state = values
            if last_state.get("status") in ("done", "failed"):
                outcome = str(last_state["status"])
                logger.info(
                    "run_resumed_completed",
                    extra={"run_id": run_id, "status": outcome},
                )

        if outcome is None:
            graph = self._graph_factory()
            input_arg: dict[str, Any] | None = (
                None if checkpoint is not None else initial_state(run["task"], project)
            )
            if checkpoint is not None:
                logger.info(
                    "run_resumed_from_checkpoint",
                    extra={"run_id": run_id, "attempt": run.get("attempts")},
                )
            try:
                if _accepts_config(graph):
                    stream = graph.astream(input_arg, config=config)
                else:
                    stream = graph.astream(input_arg)
                async for event in self._iter_events(
                    stream,
                    run_id=run_id,
                    started=started,
                    deadline=deadline,
                    on_state=lambda state: self._on_state(run, state),
                ):
                    if isinstance(event, dict):
                        for node_name, node_state in event.items():
                            if not isinstance(node_state, dict):
                                continue
                            last_state = node_state
                            payload = _node_event_payload(node_name, node_state)
                            if run.get("request_id"):
                                payload["request_id"] = run["request_id"]
                            self.store.append_event(run_id, payload)
                            self.store.update_progress(
                                run_id,
                                iteration=node_state.get("iteration"),
                                fix_attempts=node_state.get("fix_attempts"),
                                tests_passed=node_state.get("tests_passed"),
                            )
                            logger.info(
                                "run_node",
                                extra={
                                    "run_id": run_id,
                                    "node": node_name,
                                    "status": node_state.get("status"),
                                    "iteration": node_state.get("iteration"),
                                },
                            )
                if self.store.is_cancel_requested(run_id):
                    stop_reason = "cancelled"
                elif time.monotonic() >= deadline and last_state.get("status") not in ("done", "failed"):
                    stop_reason = "timeout"
            except Exception as e:
                logger.exception("run_failed", extra={"run_id": run_id})
                error_message = f"{type(e).__name__}: {e}"
                stop_reason = "error"

        files = self._project_files(project)
        if outcome is None:
            if stop_reason == "cancelled":
                outcome = "cancelled"
                error_message = error_message or "Run cancelled"
                self.store.append_event(
                    run_id,
                    {
                        "node": "error",
                        "error": error_message,
                        "iteration": last_state.get("iteration"),
                        "fix_attempts": last_state.get("fix_attempts"),
                        "cancelled": True,
                    },
                )
            elif stop_reason == "timeout":
                outcome = "timeout"
                error_message = f"Run exceeded the {settings.run_timeout}s wall-clock limit"
                self.store.append_event(
                    run_id,
                    {
                        "node": "error",
                        "error": error_message,
                        "iteration": last_state.get("iteration"),
                        "fix_attempts": last_state.get("fix_attempts"),
                    },
                )
            elif stop_reason == "error":
                outcome = "error"
                self.store.append_event(
                    run_id,
                    {
                        "node": "error",
                        "error": error_message,
                        "iteration": last_state.get("iteration"),
                        "fix_attempts": last_state.get("fix_attempts"),
                    },
                )
            else:
                outcome = str(last_state.get("status") or "done")
                if self.store.is_cancel_requested(run_id) and outcome not in TERMINAL_STATUSES:
                    outcome = "cancelled"

        result = _result_payload(run, outcome, last_state, files)
        if outcome in ("error", "timeout", "cancelled"):
            result["error"] = error_message
        self.store.append_event(run_id, _done_event_payload(run, outcome, last_state, files))
        self.store.finish_run(run_id, outcome, result=result, error=error_message)
        duration = time.monotonic() - started_logged
        METRICS.inc("runs_finished_total", labels={"status": outcome})
        METRICS.observe("run_duration_seconds", duration, labels={"status": outcome})
        logger.info(
            "run_finished",
            extra={
                "run_id": run_id,
                "status": outcome,
                "duration_ms": round(duration * 1000, 2),
                "tests_passed": bool(last_state.get("tests_passed")),
            },
        )

    async def _iter_events(
        self,
        stream: Any,
        *,
        run_id: str,
        started: float,
        deadline: float,
        on_state: Callable[[dict[str, Any]], None],
    ) -> Any:
        """Yield stream events, interrupting the graph on cancel or timeout."""
        del on_state
        iterator = stream.__aiter__()
        try:
            while True:
                stop_reason = self._stop_reason(run_id, started, deadline)
                if stop_reason:
                    return
                next_task = asyncio.create_task(iterator.__anext__())
                while not next_task.done():
                    stop_reason = self._stop_reason(run_id, started, deadline)
                    if stop_reason:
                        next_task.cancel()
                        with contextlib.suppress(BaseException):
                            await next_task
                        return
                    await asyncio.wait({next_task}, timeout=0.05)
                try:
                    event = next_task.result()
                except StopAsyncIteration:
                    return
                if self._stop_reason(run_id, started, deadline):
                    return
                yield event
        finally:
            with contextlib.suppress(Exception):
                await stream.aclose()

    def _stop_reason(self, run_id: str, started: float, deadline: float) -> str | None:
        if self.store.is_cancel_requested(run_id):
            return "cancelled"
        if time.monotonic() >= deadline:
            return "timeout"
        del started
        return None

    def _on_state(self, run: dict[str, Any], state: dict[str, Any]) -> None:
        del run, state

    def _project_files(self, project: str) -> list[str]:
        try:
            from app.tools.file_tools import list_files

            return list_files(project)
        except Exception:
            return []

    def _append_terminal_events(self, run: dict[str, Any], status: str, state: dict[str, Any]) -> None:
        run_id = run["run_id"]
        if self.store.has_done_event(run_id):
            return
        files = self._project_files(run["project_name"])
        if status == "cancelled":
            self.store.append_event(
                run_id,
                {
                    "node": "error",
                    "error": "Run cancelled before it started",
                    "iteration": state.get("iteration"),
                    "fix_attempts": state.get("fix_attempts"),
                    "cancelled": True,
                },
            )
        self.store.append_event(run_id, _done_event_payload(run, status, state, files))

    def _record_terminal_failure(
        self,
        run: dict[str, Any],
        status: str,
        state: dict[str, Any],
        *,
        error: str,
    ) -> None:
        try:
            files = self._project_files(run["project_name"])
            result = _result_payload(run, status, state, files)
            result["error"] = error
            self._append_terminal_events(run, status, state)
            self.store.finish_run(run["run_id"], status, result=result, error=error)
            METRICS.inc("runs_finished_total", labels={"status": status})
        except Exception:
            logger.exception("run_failure_record_failed", extra={"run_id": run["run_id"]})


_service: RunService | None = None
_service_lock = threading.Lock()


def get_service(*, graph_factory: Callable[[], Any] | None = None) -> RunService:
    global _service
    with _service_lock:
        if _service is None:
            _service = RunService(graph_factory=graph_factory)
        return _service


def reset_service() -> None:
    global _service
    with _service_lock:
        if _service is not None:
            _service.stop()
        _service = None
