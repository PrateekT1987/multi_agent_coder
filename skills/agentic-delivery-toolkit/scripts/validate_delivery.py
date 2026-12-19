#!/usr/bin/env python3
"""One preflight/final-validation command for an agent-built project.

Combines the deterministic checks from ``multi_agent_coder``:

1. optional CLI acceptance-test generation (read-only, from the task spec)
2. Python syntax check across project files
3. test/source coherence checks
4. security and definition-of-done gates
5. repair-queue mapping, plus an optional isolated Docker test run

Exit code 0 means every enabled check passed; 1 means issues or failing tests;
2 means a usage/tooling error (for example Docker unavailable).
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _project import list_files, load_manifest, project_root, read_file  # noqa: E402
from check_coherence import (  # noqa: E402
    Issue,
    build_coherence_queue,
    check_project,
)
from check_gates import build_gate_queue, check_project_gates  # noqa: E402
from generate_acceptance import generate_for_project  # noqa: E402
from repair_queue import build_fix_queue, merge_repair_queues  # noqa: E402
from run_sandbox import run_in_sandbox  # noqa: E402


def check_syntax(project: str | Path) -> list[Issue]:
    """Every Python file must parse before we spend time on deeper checks."""
    root = project_root(project)
    issues: list[Issue] = []
    for path in list_files(root):
        if not path.endswith(".py"):
            continue
        try:
            ast.parse(read_file(root, path))
        except SyntaxError as exc:
            issues.append(Issue(path, f"syntax error at line {exc.lineno}: {exc.msg}"))
    return issues


def _syntax_queue(issues: list[Issue]) -> list[dict]:
    by_path: dict[str, list[str]] = {}
    for issue in issues:
        by_path.setdefault(issue.test_file, []).append(issue.message)
    return [
        {"path": path, "purpose": ("Fix syntax error: " + "; ".join(messages[:2]))[:500]}
        for path, messages in by_path.items()
    ]


def validate_project(
    project: str | Path,
    task: str,
    *,
    manifest: list[dict] | None = None,
    generate_acceptance: bool = False,
    acceptance_timeout: int = 30,
    run_tests: bool = False,
    test_command: str = "pytest -v",
    sandbox_timeout: int = 300,
    sandbox_image: str = "agent-sandbox:py3.11",
    cache_dir: str | Path = ".sandbox-cache",
    static_only: bool = False,
) -> dict:
    """Run the deterministic validation pipeline and return a JSON-ready result."""
    root = project_root(project)
    acceptance_result: dict = {"generated": False}

    if generate_acceptance:
        acceptance_result = generate_for_project(root, task, timeout=acceptance_timeout, write=True)

    syntax_issues = check_syntax(root)
    coherence_issues = [] if static_only else check_project(root)
    gate_issues = [] if static_only else check_project_gates(root, task, manifest)

    all_issues = [*syntax_issues, *coherence_issues, *gate_issues]
    repair_queue = merge_repair_queues(
        _syntax_queue(syntax_issues),
        build_coherence_queue(coherence_issues),
        build_gate_queue(gate_issues),
    )

    tests_result: dict | None = None
    passed = not all_issues
    unavailable = False
    if run_tests and not all_issues:
        tests_result = run_in_sandbox(
            root,
            test_command,
            timeout=sandbox_timeout,
            image=sandbox_image,
            cache_dir=cache_dir,
            compile_gate=True,
        )
        passed = bool(tests_result.get("success"))
        unavailable = bool(tests_result.get("unavailable"))
        if not passed and not unavailable:
            failure_queue = build_fix_queue(root, tests_result.get("logs", ""))
            repair_queue = merge_repair_queues(repair_queue, failure_queue)

    return {
        "passed": passed and not unavailable,
        "unavailable": unavailable,
        "syntax_issues": [issue.to_dict() for issue in syntax_issues],
        "coherence_issues": [issue.to_dict() for issue in coherence_issues],
        "gate_issues": [issue.to_dict() for issue in gate_issues],
        "issues": [issue.to_dict() for issue in all_issues],
        "repair_queue": repair_queue,
        "acceptance": acceptance_result,
        "tests": tests_result,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Project directory")
    parser.add_argument("--task", required=True, help="Task/spec text")
    parser.add_argument("--manifest", help="JSON manifest file (list or {file_manifest: [...]})")
    parser.add_argument(
        "--generate-acceptance",
        action="store_true",
        help="Generate deterministic CLI acceptance tests from the task spec first",
    )
    parser.add_argument("--acceptance-timeout", type=int, default=30, help="Per-command acceptance timeout")
    parser.add_argument("--run-tests", action="store_true", help="Run tests in the Docker sandbox")
    parser.add_argument("--test-command", default="pytest -v", help="Sandbox test command")
    parser.add_argument("--sandbox-timeout", type=int, default=300, help="Sandbox timeout in seconds")
    parser.add_argument("--image", default="agent-sandbox:py3.11", help="Sandbox image")
    parser.add_argument("--cache-dir", default=".sandbox-cache", help="Sandbox dependency cache")
    parser.add_argument(
        "--static-only",
        action="store_true",
        help="Only check syntax; skip coherence and gate checks",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")
    args = parser.parse_args(argv)

    try:
        result = validate_project(
            args.project,
            args.task,
            manifest=load_manifest(args.manifest),
            generate_acceptance=args.generate_acceptance,
            acceptance_timeout=args.acceptance_timeout,
            run_tests=args.run_tests,
            test_command=args.test_command,
            sandbox_timeout=args.sandbox_timeout,
            sandbox_image=args.image,
            cache_dir=args.cache_dir,
            static_only=args.static_only,
        )
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        if result["acceptance"].get("generated"):
            print(f"Acceptance tests: {result['acceptance']['test_path']}")
        if result["issues"]:
            print(f"Static issues: {len(result['issues'])}")
            for issue in result["issues"][:30]:
                print(f"- {issue['file']}: {issue['message']}")
        else:
            print("Static checks passed")
        if result["tests"] is not None:
            print("Sandbox tests:", "PASS" if result["tests"]["success"] else "FAIL")
            if not result["tests"]["success"]:
                print(result["tests"].get("logs", "")[-2000:])
        if result["repair_queue"]:
            print("Repair queue:")
            for item in result["repair_queue"]:
                print(f"- {item['path']}: {item['purpose']}")
        print("Delivery validation:", "PASS" if result["passed"] else "FAIL")

    if result["passed"]:
        return 0
    return 2 if result["unavailable"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
