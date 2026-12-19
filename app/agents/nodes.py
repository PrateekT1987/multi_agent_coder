import ast
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from app.agents.prompts import CODER_PROMPT, PLANNER_PROMPT, REVIEWER_PROMPT, TESTER_PROMPT
from app.core.config import settings
from app.core.llm import get_llm
from app.core.observability import log_llm_call
from app.graph.state import CodingState
from app.skills import SkillContext, render_skills, select_skills
from app.tools.acceptance import (
    is_generated_test,
    parse_cli_spec,
    pick_entry_path,
    render_acceptance_tests,
)
from app.tools.coherence import (
    api_summary,
    build_coherence_queue,
    check_project,
    check_source_file,
    check_test_file,
    format_issues,
)
from app.tools.file_tools import get_all_files_content, list_files, write_file
from app.tools.gates import build_gate_queue, check_project_gates, check_security
from app.tools.rag import retrieve_context
from app.tools.sandbox import run_in_sandbox

logger = logging.getLogger(__name__)

DEFAULT_MANIFEST = [
    {"path": "src/main.py", "purpose": "main app"},
    {"path": "requirements.txt", "purpose": "deps"},
    {"path": "tests/test_main.py", "purpose": "tests"},
]


def strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        nl = text.find("\n")
        text = text[nl + 1 :] if nl != -1 else text
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    return text.strip()


def parse_json_output(text: str) -> dict:
    """qwen2.5-coder:3b sometimes wraps JSON in ```json fences or prose."""
    if not text:
        return {}
    text = strip_fences(text)

    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
        return {"result": data}
    except Exception:
        pass

    # salvage the outermost object even if surrounded by prose
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(text[start : end + 1])
            if isinstance(data, dict):
                return data
        except Exception as e:
            logger.warning(
                "llm_json_parse_failed",
                extra={"error_type": type(e).__name__, "response_chars": len(text)},
            )
    else:
        logger.warning("llm_json_parse_failed", extra={"response_chars": len(text)})
    return {}


def extract_code(data: dict) -> str | None:
    """Pull a usable source file out of the model response, or None if unusable."""
    content = data.get("content")
    if isinstance(content, list):
        content = "".join(str(c) for c in content)
    if not isinstance(content, str) or not content.strip():
        return None
    content = strip_fences(content)
    if not content.strip():
        return None
    # Guard against the model echoing raw JSON instead of code
    if content.lstrip().startswith("{") and '"content"' in content:
        return None
    return content


def _log(state: CodingState, msg: str) -> None:
    state["logs"] = [*(state.get("logs") or []), msg]


def safe_invoke(llm, prompt: str) -> str:
    """
    Invoke the LLM with a hard wall-clock deadline.

    ChatOllama streams SSE internally (which resets httpx read timeouts per chunk),
    so we force stream=False AND guard with a future timeout. On timeout/transport
    errors we return '' so the graph keeps moving instead of hanging forever.
    """
    timeout = settings.llm_request_timeout
    started = time.monotonic()
    ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="llm-call")
    try:
        future = ex.submit(llm.invoke, prompt, stream=False)
        resp = future.result(timeout=timeout)
        content = getattr(resp, "content", "") or ""
        log_llm_call("success" if content else "empty", time.monotonic() - started)
        return content
    except Exception as e:
        duration = time.monotonic() - started
        log_llm_call("timeout" if "Timeout" in type(e).__name__ else "error", duration)
        logger.warning(
            "llm_invoke_failed",
            extra={
                "error_type": type(e).__name__,
                "timeout_s": timeout,
                "duration_ms": round(duration * 1000, 2),
            },
        )
        return ""
    finally:
        ex.shutdown(wait=False, cancel_futures=True)


def _clean_manifest(raw: Any) -> list[dict]:
    if not isinstance(raw, list):
        return list(DEFAULT_MANIFEST)
    out = []
    for item in raw:
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].strip():
            out.append({"path": item["path"].strip(), "purpose": str(item.get("purpose", ""))})
        elif isinstance(item, str) and item.strip():
            out.append({"path": item.strip(), "purpose": ""})
    return out or list(DEFAULT_MANIFEST)


def _clean_plan(raw: Any, task: str) -> list[str]:
    if isinstance(raw, list):
        plan = [str(p) for p in raw if str(p).strip()]
        if plan:
            return plan
    return [task]


def sanitize_run_command(command: str) -> str:
    """Only let test-ish, shell-safe commands through to the sandbox/fallback."""
    command = (command or "").strip()
    if not command or not re.fullmatch(r"[A-Za-z0-9 _./=:%'\-]*", command):
        return "pytest -v"
    if "pytest" not in command and "unittest" not in command:
        return "pytest -v"
    return command


# Unambiguous pip resolution failures - only requirements.txt can fix these.
# NB: never match generic text like "pip install" - pip's own success notice
# ("To update, run: pip install --upgrade pip") appears in every run's logs.
PIP_RESOLVE_MARKERS = (
    "no matching distribution",
    "could not find a version that satisfies",
    "could not find a version that matches",
    "invalid requirement",
    "no versions found",
)

# Tracebacks name the real offending files; import errors name the missing export.
TRACEBACK_FILE_RE = re.compile(r'File "([^"]+\.py)"')
IMPORT_NAME_RE = re.compile(r"cannot import name '[^']+' from '([^']+)'")


def is_test_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    return (
        (path.startswith("tests/") and name.endswith(".py"))
        or name.startswith("test_")
        or name.endswith("_test.py")
    )


def normalize_requirements(content: str) -> str:
    """Loosen exact pins from the small model.

    qwen2.5-coder:3b writes pins like ``fastapi==0.114`` that pip cannot match
    against real releases (``0.114.0``); it also echoes a broken file verbatim
    on repair passes. Converting ``pkg==X`` to ``pkg>=X`` lets pip resolve any
    real release, matching the prompt rule (prefer >=).
    """
    return re.sub(r"(?m)^([A-Za-z0-9][A-Za-z0-9._-]*(?:\[[^\]]+\])?)==", r"\1>=", content)


def _merge_queue(*queues: list[dict]) -> list[dict]:
    """Merge repair queues by path, appending purposes instead of dropping them."""
    merged: dict[str, dict] = {}
    order: list[str] = []
    for queue in queues:
        for item in queue:
            existing = merged.get(item["path"])
            if existing is None:
                merged[item["path"]] = {"path": item["path"], "purpose": item["purpose"]}
                order.append(item["path"])
            elif item["purpose"] and item["purpose"] not in existing["purpose"]:
                existing["purpose"] = (existing["purpose"] + "; " + item["purpose"])[:500]
    return [merged[path] for path in order]


def build_fix_queue(project_name: str, test_logs: str) -> list[dict]:
    """Map sandbox failure output to the files the coder should repair."""
    logs = (test_logs or "").lower()
    project_files = list_files(project_name)
    # Deterministic acceptance tests are read-only: repair the app, never the test.
    test_files = [f for f in project_files if is_test_file(f) and not is_generated_test(f)]
    entry_path = pick_entry_path(project_files)
    queue: list[dict] = []

    if "requirements.txt" in project_files and any(m in logs for m in PIP_RESOLVE_MARKERS):
        # Unambiguous dependency-resolution failure; tests/src are healthy and get
        # re-queued from fresh logs once deps install (saves a whole repair round).
        return [{"path": "requirements.txt", "purpose": "Fix dependencies so the test install succeeds"}]

    # A missing third-party module usually means requirements.txt omitted a dep;
    # project-internal import failures (src./tests.) are code bugs, not dep bugs.
    missing = re.findall(r"no module named '([^']+)'", logs)
    if "requirements.txt" in project_files and (
        ("modulenotfounderror" in logs or "cannot find module" in logs)
        and (not missing or any(m.split(".")[0] not in ("src", "tests") for m in missing))
    ):
        queue.append(
            {"path": "requirements.txt", "purpose": "Add the missing dependency to requirements.txt"}
        )

    # Repair targets the generic heuristic would miss: files in the traceback and
    # the module an `ImportError: cannot import name ...` points at.
    raw = test_logs or ""
    project_set = set(project_files)

    def _rel(raw_path: str) -> str:
        rel = raw_path.replace("\\", "/")
        return rel.split("/ws/", 1)[1] if "/ws/" in rel else rel

    extra: list[str] = []
    for raw_path in TRACEBACK_FILE_RE.findall(raw):
        rel = _rel(raw_path)
        if rel in project_set and not is_test_file(rel) and rel not in extra:
            extra.append(rel)
    for module in IMPORT_NAME_RE.findall(raw):
        rel = module.replace(".", "/") + ".py"
        if rel in project_set and rel not in extra:
            extra.append(rel)
    for module in re.findall(r"no module named '([^']+)'", raw):
        rel = module.replace(".", "/") + ".py"
        if rel in project_set and rel not in extra:
            extra.append(rel)
    for rel in extra[:4]:
        queue.append({"path": rel, "purpose": "Fix the failing import/traceback in this file"})

    for tf in test_files[:1]:
        queue.append(
            {"path": tf, "purpose": "Fix test imports, fixtures and assertions so pytest collects and passes"}
        )
    if "test_acceptance_spec" in raw and entry_path:
        queue.append(
            {
                "path": entry_path,
                "purpose": "Make the CLI satisfy the deterministic acceptance tests "
                "(help, exit codes, persistence, documented commands)",
            }
        )
    queue.append(
        {
            "path": entry_path or "src/main.py",
            "purpose": "Fix application code so the failing tests pass",
        }
    )

    return _merge_queue(queue)


def planner_node(state: CodingState) -> CodingState:
    llm = get_llm(temperature=0.1, json_mode=True, num_predict=2048)
    skill_ids = select_skills(SkillContext(node="planner", task=state["task"]))
    prompt = PLANNER_PROMPT.format(task=state["task"], skills=render_skills(skill_ids))
    data = parse_json_output(safe_invoke(llm, prompt))

    state["plan"] = _clean_plan(data.get("plan"), state["task"])
    state["architecture"] = str(data.get("architecture") or "FastAPI + pytest")
    state["file_manifest"] = _clean_manifest(data.get("file_manifest"))
    state["status"] = "scaffolding"
    state["iteration"] = 0
    _log(
        state,
        f"Plan: {state['architecture']} | {len(state['file_manifest'])} files"
        f" | skills: {', '.join(skill_ids)}",
    )
    return state


def rag_node(state: CodingState) -> CodingState:
    ctx, docs = retrieve_context(state["task"])
    state["context"] = ctx
    state["retrieved_docs"] = docs
    return state


def coder_node(state: CodingState) -> CodingState:
    llm = get_llm(temperature=0.2, json_mode=True, num_predict=settings.llm_num_predict)
    manifest = state.get("file_manifest") or []
    files = dict(state.get("files") or {})
    files_created = set(files.keys())

    # next un-scaffolded manifest entry
    next_file = next((f for f in manifest if f["path"] not in files_created), None)

    if not next_file:
        fix_queue = list(state.get("fix_queue") or [])
        if fix_queue:
            next_file = fix_queue.pop(0)
            state["fix_queue"] = fix_queue
        elif state.get("review_feedback") and not state.get("review_passed"):
            current = state.get("current_file") or {}
            next_file = {
                "path": current.get("path", manifest[0]["path"] if manifest else "src/main.py"),
                "purpose": f"Fix: {state['review_feedback']}",
            }
        else:
            state["status"] = "reviewing"
            return state

    skill_ids = select_skills(SkillContext(node="coder", task=state["task"], file_path=next_file["path"]))
    if skill_ids:
        _log(state, f"Skills {next_file['path']}: {', '.join(skill_ids)}")
    existing = get_all_files_content(state["project_name"])
    prompt = CODER_PROMPT.format(
        task=state["task"],
        architecture=state.get("architecture", ""),
        plan="\n".join(state.get("plan") or []),
        file_path=next_file["path"],
        purpose=next_file.get("purpose", ""),
        api_summary=api_summary(state["project_name"]) or "(no source modules yet)",
        skills=render_skills(skill_ids),
        existing_files=existing[:4000],
        context=(state.get("context") or "")[:2000],
    )

    data = parse_json_output(safe_invoke(llm, prompt))

    path = data.get("path") or next_file["path"]
    content = extract_code(data)

    # Never persist syntactically invalid Python: qwen2.5-coder:3b sometimes
    # emits literal "\n" sequences mid-line (double-escaped JSON strings),
    # which fails pytest collection. Discard and retry on the next pass.
    if content is not None and path.endswith(".py"):
        try:
            ast.parse(content)
        except SyntaxError as e:
            _log(state, f"SyntaxError in generated {path} line {e.lineno} ({e.msg}) - discarding")
            content = None

    if content is None:
        # never write garbage - leave the file for the next loop iteration
        _log(state, f"No usable content for {next_file['path']} (will retry)")
        state["status"] = "coding"
        state["iteration"] = state.get("iteration", 0) + 1
        return state

    if Path(path).name.startswith("requirements") and path.endswith(".txt"):
        content = normalize_requirements(content)

    try:
        write_file(state["project_name"], path, content)
        files[path] = content
        state["files"] = files
        state["current_file"] = {"path": path, "content": content, "purpose": next_file.get("purpose", "")}
        state["iteration"] = state.get("iteration", 0) + 1
        state["status"] = "coding"
        _log(state, f"Coded {path} ({len(content)} chars)")
    except Exception as e:
        _log(state, f"Write failed {path}: {e}")

    if len(files) >= len(manifest):
        state["status"] = "reviewing"
    return state


def reviewer_node(state: CodingState) -> CodingState:
    current = state.get("current_file")
    if not current:
        state["review_passed"] = True
        state["review_feedback"] = "APPROVE - no file"
        return state

    path = current["path"]
    content = current["content"]

    # Deterministic gates: no LLM call when the file provably contradicts the
    # source API, uses a name it never imports, or trips a security rule.
    skill_ids = select_skills(SkillContext(node="reviewer", task=state.get("task") or "", file_path=path))
    if skill_ids:
        _log(state, f"Skills {path}: {', '.join(skill_ids)}")
    if is_test_file(path):
        issues = check_test_file(state.get("project_name") or "", path, content)
    elif path.endswith(".py"):
        issues = check_source_file(path, content)
        if settings.static_gates:
            issues = [*issues, *check_security(path, content)]
    else:
        issues = []
    if issues:
        passed = False
        feedback = "REVISE: " + "; ".join(issue.message for issue in issues[:3])
        _log(state, f"Review {path}: static gate failed - {issues[0].message[:140]}")
    else:
        llm = get_llm(temperature=0.1, json_mode=True, num_predict=2048)
        prompt = REVIEWER_PROMPT.format(
            file_path=path,
            content=content[:8000],
            api_summary=api_summary(state.get("project_name") or "") or "(none)",
            skills=render_skills(skill_ids),
        )
        data = parse_json_output(safe_invoke(llm, prompt))

        if not data:
            # Fail closed: an unavailable/unparseable reviewer must never approve.
            _log(state, f"Review {path}: reviewer unavailable (no parseable verdict) - failing closed")
            passed = False
            feedback = "REVISE: reviewer produced no parseable verdict"
        else:
            passed = bool(data.get("passed", False))
            feedback = str(data.get("feedback") or ("APPROVE" if passed else "REVISE (no detail)"))

    # Deterministic guard: the small model ships a nonexistent "dotenv" package
    # even when the prompt explicitly forbids it; catch it without an LLM round.
    if path == "requirements.txt" and re.search(r"(?im)^\s*dotenv\b", current["content"]):
        passed = False
        feedback = "REVISE: PyPI package is python-dotenv, not dotenv (dotenv==0.20.0 does not exist)"

    # Per-file revise cap: stop the model from REVISE-looping one file forever.
    revises = dict(state.get("file_revises") or {})
    if passed:
        revises[path] = 0
    else:
        count = revises.get(path, 0) + 1
        revises[path] = count
        if count >= settings.file_revise_limit:
            passed = True
            feedback = f"APPROVE (auto after {count} review rounds): {feedback[:200]}"
            _log(state, f"Review {path}: revise limit reached, accepting")
    state["file_revises"] = revises

    state["review_passed"] = passed
    state["review_feedback"] = feedback
    _log(state, f"Review {path}: {feedback[:100]}")

    if not passed or len(state.get("files") or {}) < len(state.get("file_manifest") or []):
        state["status"] = "coding"
    else:
        state["status"] = "testing"
    return state


def _record_failure(state: CodingState, logs: str, queue: list[dict] | None = None) -> CodingState:
    """Shared failure path for sandbox failures and static pre-flight failures."""
    state["test_results"] = logs
    state["tests_passed"] = False
    if state.get("fix_attempts", 0) + 1 < settings.max_iterations:
        attempts = state.get("fix_attempts", 0) + 1
        state["fix_attempts"] = attempts
        state["status"] = "coding"
        state["review_feedback"] = f"Fix tests: {logs[:1000]}"
        state["review_passed"] = False
        state["fix_queue"] = queue or build_fix_queue(state["project_name"], logs)
        _log(state, f"Queued fixes (attempt {attempts}): {[f['path'] for f in state['fix_queue']]}")
    else:
        state["fix_attempts"] = state.get("fix_attempts", 0) + 1
        state["status"] = "failed"
    return state


def tester_node(state: CodingState) -> CodingState:
    llm = get_llm(temperature=0.2, json_mode=True, num_predict=1536)
    files_summary = "\n".join(f"{k}: {len(v)} chars" for k, v in (state.get("files") or {}).items())

    skill_ids = select_skills(
        SkillContext(
            node="tester",
            task=state["task"],
            repairing=state.get("fix_attempts", 0) > 0,
        )
    )
    if skill_ids:
        _log(state, f"Skills tester: {', '.join(skill_ids)}")
    prompt = TESTER_PROMPT.format(
        files=files_summary,
        task=state["task"],
        skills=render_skills(skill_ids),
    )
    data = parse_json_output(safe_invoke(llm, prompt))

    project_files = list_files(state["project_name"])
    test_files = [f for f in project_files if is_test_file(f)]

    # Deterministic QA step: make project-root imports (from src.main import app) work under pytest
    if "pytest.ini" not in project_files and "pyproject.toml" not in project_files:
        try:
            write_file(state["project_name"], "pytest.ini", "[pytest]\npythonpath = .\ntestpaths = tests\n")
            _log(state, "Wrote pytest.ini (pythonpath=.)")
        except Exception as e:
            _log(state, f"pytest.ini write failed: {e}")

    if data.get("test_path") and data.get("test_content") and not test_files:
        generated = strip_fences(str(data["test_content"]))
        if str(data["test_path"]).endswith(".py"):
            try:
                ast.parse(generated)
            except SyntaxError as e:
                _log(state, f"Generated {data['test_path']} has SyntaxError line {e.lineno} - not writing")
                generated = None
        if generated is not None:
            try:
                write_file(state["project_name"], data["test_path"], generated)
                files = dict(state.get("files") or {})
                files[data["test_path"]] = generated
                state["files"] = files
            except Exception as e:
                _log(state, f"Test write failed: {e}")

    # Deterministic acceptance tests derived from the task spec (CLI tasks only).
    # They drive the real CLI in a temp dir and are read-only: when one fails the
    # fix queue targets the entry point, never this file.
    if settings.acceptance_tests:
        spec = parse_cli_spec(state["task"], project_files)
        if spec is not None:
            try:
                content = render_acceptance_tests(spec)
                write_file(state["project_name"], spec.test_path, content)
                files = dict(state.get("files") or {})
                files[spec.test_path] = content
                state["files"] = files
                names = ", ".join(c.name for c in spec.commands)
                _log(state, f"Wrote {spec.test_path} from the spec (commands: {names})")
            except Exception as e:
                _log(state, f"Acceptance test generation failed: {e}")

    # Cheap static gates before spending a sandbox run: a test that contradicts
    # the source API cannot even be collected, and a security or definition-of-done
    # finding would fail the review anyway.
    coherence_issues = check_project(state["project_name"])
    gate_issues = check_project_gates(state["project_name"], state["task"], state.get("file_manifest") or [])
    issues = [*coherence_issues, *gate_issues]
    if issues:
        details = format_issues(issues)
        _log(state, f"Pre-flight gates: {len(issues)} issue(s) - skipping sandbox")
        queue = _merge_queue(
            build_coherence_queue(coherence_issues),
            build_gate_queue(gate_issues),
        )
        return _record_failure(state, f"Static gates failed:\n{details}", queue=queue)

    run_cmd = sanitize_run_command(str(data.get("run_command") or "pytest -v"))
    result = run_in_sandbox(state["project_name"], run_cmd, compile_gate=True)
    state["test_results"] = result["logs"]
    state["tests_passed"] = result["success"]
    if result.get("unavailable"):
        # No sandbox: fail fast instead of re-coding against an environment we don't have.
        state["status"] = "failed"
        state["fix_queue"] = []
        _log(state, "Sandbox unavailable - run failed instead of executing generated code on the host")
        return state
    _log(state, f"Tests: {'PASS' if result['success'] else 'FAIL'} - {run_cmd}")

    if result["success"]:
        state["status"] = "done"
        state["fix_queue"] = []
    else:
        return _record_failure(state, result["logs"])
    return state
