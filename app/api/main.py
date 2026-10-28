import asyncio
import json
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.api.security import (
    acquire_run_slot,
    check_rate_limit,
    release_run_slot,
    require_api_key,
)
from app.core.config import settings
from app.graph.builder import get_graph
from app.tools.file_tools import get_project_root, list_files
from app.tools.sandbox import sandbox_status

app = FastAPI(title="Multi-Agent Greenfield Coder", version="1.0.0")

PROJECT_NAME_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"


class TaskRequest(BaseModel):
    task: str = Field(min_length=1, max_length=4000)
    project_name: str = Field(default="my-greenfield-app", pattern=PROJECT_NAME_PATTERN)
    stream: bool = True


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
    }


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


async def event_streamer(task: str, project_name: str):
    """SSE stream that always terminates with a status-bearing `done` event."""
    graph = get_graph()
    started = time.monotonic()
    last_state: dict[str, Any] = {}
    outcome = "error"

    try:
        async for event in graph.astream(initial_state(task, project_name)):
            if time.monotonic() - started > settings.run_timeout:
                yield _sse(
                    {
                        "node": "error",
                        "error": f"Run exceeded the {settings.run_timeout}s wall-clock limit",
                        "iteration": last_state.get("iteration"),
                        "fix_attempts": last_state.get("fix_attempts"),
                    }
                )
                outcome = "timeout"
                break
            for node_name, node_state in event.items():
                last_state = node_state
                current = node_state.get("current_file") or {}
                yield _sse(
                    {
                        "node": node_name,
                        "status": node_state.get("status"),
                        "logs": (node_state.get("logs") or [])[-3:],
                        "iteration": node_state.get("iteration"),
                        "fix_attempts": node_state.get("fix_attempts"),
                        "current_file": current.get("path"),
                        "review": node_state.get("review_feedback"),
                        "tests_passed": node_state.get("tests_passed"),
                    }
                )
                await asyncio.sleep(0.05)
        else:
            outcome = last_state.get("status") or "done"
    except Exception as e:
        yield _sse(
            {
                "node": "error",
                "error": f"{type(e).__name__}: {e}",
                "iteration": last_state.get("iteration"),
                "fix_attempts": last_state.get("fix_attempts"),
            }
        )
        outcome = "error"

    try:
        final_files = list_files(project_name)
    except Exception:
        final_files = []
    yield _sse(
        {
            "node": "done",
            "status": outcome,
            "project": project_name,
            "files": final_files,
            "tests_passed": bool(last_state.get("tests_passed")),
            "iteration": last_state.get("iteration"),
            "fix_attempts": last_state.get("fix_attempts"),
        }
    )


async def _stream_with_slot(task: str, project_name: str):
    try:
        async for chunk in event_streamer(task, project_name):
            yield chunk
    finally:
        release_run_slot()


@app.post("/run")
async def run_task(req: TaskRequest, key: str = Depends(require_api_key)):
    check_rate_limit(key)
    acquire_run_slot()
    if req.stream:
        return StreamingResponse(
            _stream_with_slot(req.task, req.project_name),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    try:
        return await _run_blocking(req)
    finally:
        release_run_slot()


@app.post("/run/sync")
async def run_sync(req: TaskRequest, key: str = Depends(require_api_key)):
    check_rate_limit(key)
    acquire_run_slot()
    try:
        return await _run_blocking(req)
    finally:
        release_run_slot()


async def _run_blocking(req: TaskRequest):
    graph = get_graph()
    try:
        final_state = await asyncio.wait_for(
            graph.ainvoke(initial_state(req.task, req.project_name)),
            timeout=settings.run_timeout,
        )
    except TimeoutError as e:
        raise HTTPException(
            status_code=504,
            detail=f"Run exceeded the {settings.run_timeout}s wall-clock limit",
        ) from e
    return JSONResponse(
        {
            "project_name": req.project_name,
            "status": final_state.get("status"),
            "files": list_files(req.project_name),
            "logs": final_state.get("logs", []),
            "test_results": (final_state.get("test_results") or "")[:5000],
            "architecture": final_state.get("architecture"),
            "plan": final_state.get("plan", []),
            "fix_attempts": final_state.get("fix_attempts", 0),
            "tests_passed": bool(final_state.get("tests_passed")),
        }
    )
