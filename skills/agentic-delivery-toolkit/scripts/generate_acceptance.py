#!/usr/bin/env python3
"""Deterministically generate CLI acceptance tests from a task specification.

Ported from ``multi_agent_coder``'s ``app/tools/acceptance.py`` without runtime
settings. For command-line specs the script parses the documented commands and
writes a fixed pytest suite that drives the real CLI as a user would
(``python -m <entry>`` in a temp dir). The suite is read-only: a failure always
means the application must change, never the generated test.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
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


def project_root(project: str | Path) -> Path:
    """Resolve a project directory and refuse paths that are not directories."""
    root = Path(project).expanduser().resolve()
    if not root.exists():
        raise ValueError(f"Project directory does not exist: {root}")
    if not root.is_dir():
        raise ValueError(f"Project path is not a directory: {root}")
    return root


def safe_path(root: Path, relative_path: str) -> Path:
    """Resolve ``relative_path`` inside ``root``; block traversal."""
    target = (root / relative_path).resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"Path traversal blocked: {relative_path}")
    return target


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


def write_file(project: str | Path, relative_path: str, content: str) -> Path:
    root = project_root(project)
    path = safe_path(root, relative_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


CLI_MARKERS = ("command-line", "command line", "cli", "argparse", "console script")

CREATE_NAMES = frozenset({"add", "create", "new", "insert", "append"})
LIST_NAMES = frozenset({"list", "ls", "show", "all"})
COMPLETE_NAMES = frozenset({"done", "complete", "finish", "mark"})
REMOVE_NAMES = frozenset({"remove", "delete", "rm", "del"})

SAMPLE_VALUES = {
    "title": "Acceptance alpha",
    "name": "Acceptance alpha",
    "text": "Acceptance alpha",
    "description": "Acceptance alpha",
    "note": "acceptance note",
    "amount": "12.5",
    "price": "12.5",
    "cost": "12.5",
    "category": "general",
    "tag": "general",
    "type": "general",
    "date": "2024-01-01",
    "priority": "high",
}


@dataclass(frozen=True)
class Command:
    name: str
    required: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class CLISpec:
    entry_module: str
    commands: tuple[Command, ...]
    storage_file: str | None
    wants_help: bool
    test_path: str = ACCEPTANCE_TEST_PATH


def is_generated_test(path: str) -> bool:
    return path.replace("\\", "/").endswith(ACCEPTANCE_TEST_PATH)


def pick_entry_path(project_files: list[str]) -> str | None:
    """The CLI entry file, preferring the conventional ``src/main.py``."""
    candidates = (
        "src/main.py",
        "main.py",
        "src/cli.py",
        "cli.py",
        "src/__main__.py",
        "app/main.py",
    )
    existing = set(project_files)
    return next((path for path in candidates if path in existing), None)


def pick_entry_module(project_files: list[str]) -> str | None:
    path = pick_entry_path(project_files)
    if path is None:
        return None
    module = path.removesuffix(".py").replace("/", ".")
    return module.removesuffix(".__main__")


def _split_commands(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in text:
        if char in "<[":
            depth += 1
        elif char in ">]":
            depth = max(0, depth - 1)
        if char == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip()]


def _parse_commands(task: str) -> tuple[Command, ...]:
    match = re.search(r"(?is)\bcommands?\s*:\s*(.+?)(?:\.\s|\.$|$)", task)
    if not match:
        return ()
    commands: list[Command] = []
    for segment in _split_commands(match.group(1)):
        tokens = segment.split()
        if not tokens:
            continue
        name = re.sub(r"[^a-z0-9_-]", "", tokens[0].lower())
        if not name:
            continue
        required = tuple(re.findall(r"<([A-Za-z_][A-Za-z0-9_]*)>", segment))
        flags = tuple(re.findall(r"--([A-Za-z][A-Za-z0-9_-]*)", segment))
        commands.append(Command(name=name, required=required, flags=flags))
    return tuple(commands)


def _parse_storage(task: str) -> str | None:
    match = re.search(r"([A-Za-z0-9_][A-Za-z0-9_./-]*\.json)\b", task)
    if not match:
        return None
    # Never let a spec value escape the temp working directory.
    return match.group(1).rsplit("/", 1)[-1]


def parse_cli_spec(task: str, project_files: list[str]) -> CLISpec | None:
    """Return an acceptance spec, or None when the task is not a CLI."""
    text = (task or "").lower()
    if not any(marker in text for marker in CLI_MARKERS):
        return None
    commands = _parse_commands(task)
    if len(commands) < 2:
        return None
    entry = pick_entry_module(project_files)
    if entry is None:
        return None
    return CLISpec(
        entry_module=entry,
        commands=commands,
        storage_file=_parse_storage(task),
        wants_help="argparse" in text or "--help" in text,
    )


def _sample(name: str, fallback: str) -> str:
    return SAMPLE_VALUES.get(name.lower(), fallback)


def _create_argv(create: Command | None, title: str) -> list[str] | None:
    if create is None:
        return None
    argv = [create.name]
    for placeholder in create.required:
        value = title if placeholder.lower() in {"title", "name", "text", "description"} else None
        argv.append(value or _sample(placeholder, "1"))
    return argv


def _render_help(spec: CLISpec) -> str:
    if not spec.wants_help:
        return ""
    names = ", ".join(repr(c.name) for c in spec.commands)
    return f"""
def test_help_lists_every_documented_command(tmp_path):
    result = run("--help", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    output = (result.stdout + result.stderr).lower()
    for command in ({names},):
        assert command in output, f"{{command}} missing from --help output"
"""


def _render_missing_args(spec: CLISpec) -> str:
    commands = [c for c in spec.commands if c.required]
    if not commands:
        return ""
    names = ", ".join(repr(c.name) for c in commands)
    return f"""
@pytest.mark.parametrize("command", [{names}])
def test_missing_required_arguments_fail(command, tmp_path):
    result = run(command, cwd=tmp_path)
    assert result.returncode != 0, f"{{command}} must fail without its required arguments"
"""


def _render_roundtrip(spec: CLISpec) -> str:
    create = next((c for c in spec.commands if c.name in CREATE_NAMES), None)
    listing = next((c for c in spec.commands if c.name in LIST_NAMES), None)
    complete = next((c for c in spec.commands if c.name in COMPLETE_NAMES), None)
    remove = next((c for c in spec.commands if c.name in REMOVE_NAMES), None)
    if create is None or listing is None:
        return ""
    if create.required and all(p.lower() == "id" for p in create.required):
        return ""
    alpha_argv = _create_argv(create, "Acceptance alpha")
    beta_argv = _create_argv(create, "Acceptance beta")
    if alpha_argv is None or beta_argv is None:
        return ""
    title_like = any(
        placeholder.lower() in {"title", "name", "text", "description"} for placeholder in create.required
    )
    if not title_like:
        return ""
    list_argv = [listing.name, *(["--all"] if "all" in listing.flags else [])]
    alpha = ", ".join(repr(a) for a in alpha_argv)
    beta = ", ".join(repr(a) for a in beta_argv)
    listed = ", ".join(repr(a) for a in list_argv)

    storage_block = ""
    if spec.storage_file:
        raw_text = 'data.read_text(encoding="utf-8")'
        storage_block = (
            f"    data = tmp_path / {spec.storage_file!r}\n"
            f'    assert data.is_file(), "the CLI must persist to {spec.storage_file}"\n'
            f"    json.loads({raw_text})\n"
            f'    assert "Acceptance alpha" in {raw_text}\n'
        )

    list_content = '    assert "Acceptance alpha" in listed.stdout\n'
    id_lookup = (
        '    alpha = first_id(listing.stdout, "Acceptance alpha")\n'
        '    beta = first_id(listing.stdout, "Acceptance beta")\n'
        '    assert alpha and beta, "list output must show task ids: " + listing.stdout\n'
    )
    after_remove = '    assert "Acceptance beta" not in after.stdout\n'

    done_test = ""
    if complete is not None:
        done_test = f"""
def test_documented_lifecycle(tmp_path):
    assert run({alpha}, cwd=tmp_path).returncode == 0
    assert run({beta}, cwd=tmp_path).returncode == 0
    listing = run({listed}, cwd=tmp_path)
    assert listing.returncode == 0, listing.stderr
{id_lookup}
    done = run({complete.name!r}, alpha, cwd=tmp_path)
    assert done.returncode == 0, done.stderr
"""

    remove_test = ""
    if remove is not None:
        remove_test = f"""
def test_remove_drops_the_item(tmp_path):
    assert run({alpha}, cwd=tmp_path).returncode == 0
    assert run({beta}, cwd=tmp_path).returncode == 0
    listing = run({listed}, cwd=tmp_path)
    assert listing.returncode == 0, listing.stderr
{id_lookup}
    removed = run({remove.name!r}, beta, cwd=tmp_path)
    assert removed.returncode == 0, removed.stderr
    after = run({listed}, cwd=tmp_path)
{after_remove}"""

    return f"""
def test_create_persists_and_is_listed(tmp_path):
    created = run({alpha}, cwd=tmp_path)
    assert created.returncode == 0, created.stderr
{storage_block}
    listed = run({listed}, cwd=tmp_path)
    assert listed.returncode == 0, listed.stderr
{list_content}{done_test}{remove_test}"""


def render_acceptance_tests(spec: CLISpec, timeout: int = 30) -> str:
    """Render a self-contained pytest module from the parsed spec."""
    commands = [c.name for c in spec.commands]
    required = {c.name: list(c.required) for c in spec.commands if c.required}
    storage = repr(spec.storage_file)
    body = _render_help(spec) + _render_missing_args(spec) + _render_roundtrip(spec)

    return f'''"""Acceptance tests derived from the task specification.

Generated deterministically by the orchestrator - do not edit this file.
Fix the application, not the test.

=== acceptance rest ===
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENTRY = {spec.entry_module!r}
COMMANDS = {commands!r}
REQUIRED = {required!r}
DATA_FILE = {storage}


def run(*args, cwd):
    env = {{**os.environ, "PYTHONPATH": str(ROOT)}}
    return subprocess.run(
        [sys.executable, "-m", ENTRY, *args],
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        text=True,
        capture_output=True,
        timeout={timeout},
    )


def first_id(output, title):
    for line in output.splitlines():
        if title in line:
            match = re.search(r"\\b(\\d+)\\b", line)
            if match:
                return match.group(1)
    return None
{body}'''


def generate_for_project(
    project: str | Path,
    task: str,
    *,
    output: str | None = None,
    timeout: int = 30,
    write: bool = True,
) -> dict:
    """Parse the spec for ``project`` and optionally write the acceptance file."""
    root = project_root(project)
    files = list_files(root)
    spec = parse_cli_spec(task, files)
    if spec is None:
        return {
            "generated": False,
            "reason": "task does not describe a CLI spec with >=2 commands and a known entry module",
            "project_files": files,
        }
    content = render_acceptance_tests(spec, timeout=timeout)
    target = output or spec.test_path
    target_path = None
    if write:
        target_path = str(write_file(root, target, content))
    result = {
        "generated": True,
        "test_path": target,
        "written": target_path,
        "entry_module": spec.entry_module,
        "commands": [asdict(command) for command in spec.commands],
        "storage_file": spec.storage_file,
        "wants_help": spec.wants_help,
        "read_only": True,
    }
    if not write:
        result["content"] = content
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Project directory")
    parser.add_argument("--task", required=True, help="Task/spec text")
    parser.add_argument("--output", help=f"Output path (default: {ACCEPTANCE_TEST_PATH})")
    parser.add_argument("--timeout", type=int, default=30, help="Per-command subprocess timeout")
    parser.add_argument("--dry-run", action="store_true", help="Render but do not write the file")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")
    args = parser.parse_args(argv)

    try:
        result = generate_for_project(
            args.project,
            args.task,
            output=args.output,
            timeout=args.timeout,
            write=not args.dry_run,
        )
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(result, indent=2))
    elif result["generated"]:
        verb = "would write" if args.dry_run else "wrote"
        commands = ", ".join(c["name"] for c in result["commands"])
        print(f"{verb} {result['test_path']} for {result['entry_module']} (commands: {commands})")
    else:
        print(f"skipped: {result['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
