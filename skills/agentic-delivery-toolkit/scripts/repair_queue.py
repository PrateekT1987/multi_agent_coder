#!/usr/bin/env python3
"""Map test/sandbox failures to the files a coder should repair next.

Ports the deterministic repair-routing helpers from ``multi_agent_coder``'s
``app/agents/nodes.py``. Deterministic acceptance tests are read-only: failures
map back to the application entry point, never to the generated test.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ACCEPTANCE_TEST_PATH = "tests/test_acceptance_spec.py"
IGNORED_DIRS = {
    "__pycache__",
    ".sandbox-cache",
    ".pytest_cache",
    ".ruff_cache",
    ".git",
    ".mypy_cache",
    ".venv",
    "node_modules",
}
ENTRY_CANDIDATES = (
    "src/main.py",
    "main.py",
    "src/cli.py",
    "cli.py",
    "src/__main__.py",
    "app/main.py",
)


def project_root(project: str | Path) -> Path:
    """Resolve a project directory and refuse paths that are not directories."""
    root = Path(project).expanduser().resolve()
    if not root.exists():
        raise ValueError(f"Project directory does not exist: {root}")
    if not root.is_dir():
        raise ValueError(f"Project path is not a directory: {root}")
    return root


def list_files(project: str | Path) -> list[str]:
    """Return sorted project-relative file paths, skipping caches and VCS dirs."""
    root = project_root(project)
    files: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in IGNORED_DIRS for part in rel.parts):
            continue
        files.append(rel.as_posix())
    return sorted(files)


def is_test_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    return (
        (path.startswith("tests/") and name.endswith(".py"))
        or name.startswith("test_")
        or name.endswith("_test.py")
    )


def is_generated_test(path: str) -> bool:
    return path.replace("\\", "/").endswith(ACCEPTANCE_TEST_PATH)


def pick_entry_path(project_files: list[str]) -> str | None:
    existing = set(project_files)
    return next((path for path in ENTRY_CANDIDATES if path in existing), None)


PIP_RESOLVE_MARKERS = (
    "no matching distribution",
    "could not find a version that satisfies",
    "could not find a version that matches",
    "invalid requirement",
    "no versions found",
)

TRACEBACK_FILE_RE = re.compile(r'File "([^"]+\.py)"')
IMPORT_NAME_RE = re.compile(r"cannot import name '[^']+' from '([^']+)'")


def sanitize_run_command(command: str) -> str:
    """Only let test-ish, shell-safe commands through to the sandbox/CI."""
    command = (command or "").strip()
    if not command or not re.fullmatch(r"[A-Za-z0-9 _./=:%'\-]*", command):
        return "pytest -v"
    if "pytest" not in command and "unittest" not in command:
        return "pytest -v"
    return command


def normalize_requirements(content: str) -> str:
    """Loosen exact pins from small models: ``pkg==X`` -> ``pkg>=X``."""
    return re.sub(r"(?m)^([A-Za-z0-9][A-Za-z0-9._-]*(?:\[[^\]]+\])?)==", r"\1>=", content)


def merge_repair_queues(*queues: list[dict]) -> list[dict]:
    """Merge repair queues by path, appending purposes instead of dropping them."""
    merged: dict[str, dict] = {}
    order: list[str] = []
    for queue in queues:
        for item in queue:
            path = item["path"]
            existing = merged.get(path)
            if existing is None:
                merged[path] = {"path": path, "purpose": item.get("purpose", "")}
                order.append(path)
            elif item.get("purpose") and item["purpose"] not in existing["purpose"]:
                existing["purpose"] = (existing["purpose"] + "; " + item["purpose"])[:500]
    return [merged[path] for path in order]


def build_fix_queue(project: str | Path, test_logs: str) -> list[dict]:
    """Map sandbox failure output to the files the coder should repair."""
    root = project_root(project)
    logs = (test_logs or "").lower()
    project_files = list_files(root)
    test_files = [f for f in project_files if is_test_path(f) and not is_generated_test(f)]
    entry_path = pick_entry_path(project_files)
    queue: list[dict] = []

    if "requirements.txt" in project_files and any(m in logs for m in PIP_RESOLVE_MARKERS):
        return [{"path": "requirements.txt", "purpose": "Fix dependencies so the test install succeeds"}]

    missing = re.findall(r"no module named '([^']+)'", logs)
    if "requirements.txt" in project_files and (
        ("modulenotfounderror" in logs or "cannot find module" in logs)
        and (not missing or any(m.split(".")[0] not in ("src", "tests") for m in missing))
    ):
        queue.append(
            {"path": "requirements.txt", "purpose": "Add the missing dependency to requirements.txt"}
        )

    raw = test_logs or ""
    project_set = set(project_files)

    def _rel(raw_path: str) -> str:
        rel = raw_path.replace("\\", "/")
        return rel.split("/ws/", 1)[1] if "/ws/" in rel else rel

    extra: list[str] = []
    for raw_path in TRACEBACK_FILE_RE.findall(raw):
        rel = _rel(raw_path)
        if rel in project_set and not is_test_path(rel) and rel not in extra:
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

    for test_file in test_files[:1]:
        queue.append(
            {
                "path": test_file,
                "purpose": "Fix test imports, fixtures and assertions so pytest collects and passes",
            }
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
    return merge_repair_queues(queue)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Project directory")
    parser.add_argument("--logs", help="File containing test/sandbox logs")
    parser.add_argument("--log-text", help="Test/sandbox log text")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")
    args = parser.parse_args(argv)

    if args.logs:
        try:
            logs = Path(args.logs).expanduser().read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    else:
        logs = args.log_text or ""

    try:
        queue = build_fix_queue(args.project, logs)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps({"repair_queue": queue}, indent=2))
    else:
        for item in queue:
            print(f"{item['path']}: {item['purpose']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
