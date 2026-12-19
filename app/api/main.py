import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app.api.security import (
    acquire_run_slot,
    check_rate_limit,
    release_run_slot,
    require_api_key,
)
from app.core.config import settings
from app.core.observability import (
    METRICS,
    ObservabilityMiddleware,
    configure_logging,
    current_request_id,
)
from app.graph.builder import get_graph
from app.runs import worker
from app.runs.store import TERMINAL_STATUSES
from app.runs.worker import RunService
from app.tools.file_tools import get_project_root, list_files
from app.tools.sandbox import sandbox_status

logger = logging.getLogger(__name__)
initial_state = worker.initial_state


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    service = get_run_service()
    service.start()
    logger.info("api_started")
    try:
        yield
    finally:
        service.stop()
        logger.info("api_stopped")


app = FastAPI(
    title="Multi-Agent Greenfield Coder",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(ObservabilityMiddleware)

PROJECT_NAME_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"


class TaskRequest(BaseModel):
    task: str = Field(min_length=1, max_length=4000)
    project_name: str = Field(default="my-greenfield-app", pattern=PROJECT_NAME_PATTERN)
    stream: bool = True


def _graph_factory() -> Any:
    # Resolved dynamically so tests and configuration can replace get_graph.
    return get_graph()


def get_run_service() -> RunService:
    return worker.get_service(graph_factory=_graph_factory)


def reset_run_service() -> None:
    worker.reset_service()


@app.get("/health")
def health():
    """Unauthenticated liveness probe; deliberately exposes no secrets or paths."""
    return {
        "status": "ok",
        "model": (
            f"{settings.openrouter_model} (openrouter)"
            if settings.llm_provider == "openrouter"
            else settings.ollama_model
        ),
        "auth": "enabled" if settings.api_keys.strip() else "disabled",
        "sandbox": "ok" if sandbox_status()["available"] else "unavailable",
        "max_iterations": settings.max_iterations,
        "runs": "durable",
    }


@app.get("/metrics")
def metrics():
    """Prometheus text-format metrics (protect at the ingress/network layer)."""
    try:
        service = worker.get_service(graph_factory=_graph_factory)
        service.refresh_metrics()
    except Exception:
        pass
    return Response(
        content=METRICS.render(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@app.get("/projects")
def list_projects(_: str = Depends(require_api_key)):
    ws = settings.workspace_dir
    projects = sorted(p.name for p in ws.iterdir() if p.is_dir())
    return {"projects": projects}


@app.get("/projects/{project_name}")
def get_project(project_name: str, _: str = Depends(require_api_key)):
    try:
        get_project_root(project_name, create=False)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    files = list_files(project_name)
    if not files:
        raise HTTPException(status_code=404, detail=f"Project '{project_name}' not found")
    # never leak the absolute host path
    return {"project": project_name, "files": files}


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def _done_from_run(run: dict[str, Any]) -> dict[str, Any]:
    result = run.get("result") or {}
    files = result.get("files")
    if files is None:
        try:
            files = list_files(run["project_name"])
        except Exception:
            files = []
    payload: dict[str, Any] = {
        "node": "done",
        "status": run.get("status"),
        "project": run.get("project_name"),
        "files": files,
        "tests_passed": bool(run.get("tests_passed") or result.get("tests_passed")),
        "iteration": run.get("iteration", result.get("iteration")),
        "fix_attempts": run.get("fix_attempts", result.get("fix_attempts")),
    }
    if run.get("request_id"):
        payload["request_id"] = run["request_id"]
    return payload


async def event_streamer(task: str, project_name: str, run_id: str | None = None):
    """Replay durable SSE events until the terminal `done` event arrives."""
    service = get_run_service()
    if run_id is None:
        run = service.submit(task, project_name, request_id=current_request_id())
        run_id = run["run_id"]
    after_id = 0
    while True:
        events = service.store.list_events(run_id, after_id=after_id)
        for event_id, payload in events:
            after_id = event_id
            yield _sse(payload)
            if payload.get("node") == "done":
                return
        run = service.store.get_run(run_id)
        if run is None:
            yield _sse(
                {
                    "node": "error",
                    "error": "Run record not found",
                    "run_id": run_id,
                }
            )
            yield _sse(
                {
                    "node": "done",
                    "status": "error",
                    "project": project_name,
                    "files": [],
                    "tests_passed": False,
                    "run_id": run_id,
                }
            )
            return
        if run["status"] in TERMINAL_STATUSES and not service.store.has_done_event(run_id):
            # A worker crash/restart cancelled a queued run before it could emit
            # the terminal event; preserve the SSE contract with a synthesized done.
            yield _sse(_done_from_run(run))
            return
        await asyncio.sleep(0.05)


async def _stream_with_slot(run_id: str, task: str, project_name: str):
    try:
        async for chunk in event_streamer(task, project_name, run_id=run_id):
            yield chunk
    finally:
        release_run_slot()


async def _wait_for_terminal(run_id: str) -> dict[str, Any]:
    service = get_run_service()
    while True:
        run = service.store.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
        if run["status"] in TERMINAL_STATUSES:
            return run
        await asyncio.sleep(0.05)


async def _run_blocking(req: TaskRequest, run_id: str | None = None):
    service = get_run_service()
    if run_id is None:
        run = service.submit(req.task, req.project_name, request_id=current_request_id())
        run_id = run["run_id"]
    run = await _wait_for_terminal(run_id)
    if run["status"] == "timeout":
        raise HTTPException(
            status_code=504,
            detail=run.get("error") or f"Run exceeded the {settings.run_timeout}s wall-clock limit",
        )
    if run["status"] == "error":
        raise HTTPException(status_code=500, detail=run.get("error") or "Run failed")
    if run["status"] == "cancelled":
        raise HTTPException(status_code=409, detail="Run was cancelled")
    result = run.get("result") or {}
    return JSONResponse(
        {
            "run_id": run_id,
            "project_name": req.project_name,
            "status": run["status"],
            "files": result.get("files", list_files(req.project_name)),
            "logs": result.get("logs", []),
            "test_results": (result.get("test_results") or "")[:5000],
            "architecture": result.get("architecture"),
            "plan": result.get("plan", []),
            "fix_attempts": result.get("fix_attempts", 0),
            "tests_passed": bool(run.get("tests_passed") or result.get("tests_passed")),
        },
        headers={"X-Run-Id": run_id},
    )


@app.post("/run")
async def run_task(req: TaskRequest, key: str = Depends(require_api_key)):
    check_rate_limit(key)
    acquire_run_slot()
    service = get_run_service()
    try:
        run = service.submit(req.task, req.project_name, request_id=current_request_id())
        run_id = run["run_id"]
        if req.stream:
            return StreamingResponse(
                _stream_with_slot(run_id, req.task, req.project_name),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",
                    "X-Run-Id": run_id,
                },
            )
        return await _run_blocking(req, run_id=run_id)
    except Exception:
        release_run_slot()
        raise
    finally:
        if req.stream:
            # The streaming generator owns the slot and releases it on close.
            pass


@app.post("/run/sync")
async def run_sync(req: TaskRequest, key: str = Depends(require_api_key)):
    check_rate_limit(key)
    acquire_run_slot()
    try:
        return await _run_blocking(req)
    finally:
        release_run_slot()


def _public_run(run: dict[str, Any], *, include_result: bool = False) -> dict[str, Any]:
    data = {
        "run_id": run["run_id"],
        "request_id": run.get("request_id"),
        "task": run.get("task"),
        "project_name": run.get("project_name"),
        "status": run.get("status"),
        "cancel_requested": run.get("cancel_requested"),
        "created_at": run.get("created_at"),
        "updated_at": run.get("updated_at"),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
        "attempts": run.get("attempts"),
        "worker_id": run.get("worker_id"),
        "iteration": run.get("iteration"),
        "fix_attempts": run.get("fix_attempts"),
        "tests_passed": run.get("tests_passed"),
        "error": run.get("error"),
    }
    if include_result:
        data["result"] = run.get("result")
    return data


@app.get("/runs")
def list_runs(
    status: str | None = None,
    limit: int = 50,
    _: str = Depends(require_api_key),
):
    service = get_run_service()
    runs = service.store.list_runs(status=status, limit=limit)
    return {"runs": [_public_run(run) for run in runs]}


@app.get("/runs/{run_id}")
def get_run(run_id: str, _: str = Depends(require_api_key)):
    service = get_run_service()
    run = service.store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    data = _public_run(run, include_result=True)
    data["events"] = [payload for _, payload in service.store.list_events(run_id)]
    return data


@app.post("/runs/{run_id}/cancel")
def cancel_run(run_id: str, _: str = Depends(require_api_key)):
    service = get_run_service()
    run = service.cancel(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    return _public_run(run)
