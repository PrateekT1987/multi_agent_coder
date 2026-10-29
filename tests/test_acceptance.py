"""Deterministic CLI acceptance tests derived from the task specification."""

import ast
import subprocess
import sys

import pytest

from app.tools import acceptance, file_tools

TRACKER_TASK = (
    "A command-line task tracker in Python. Tasks have id, title, priority "
    "(high/medium/low), and done flag. Commands: add <title> [--priority P], "
    "list [--all], done <id>, remove <id>. Store tasks in a local JSON file "
    "tasks.json. Include a main.py CLI entry point using argparse and pytest tests."
)

EXPENSE_TASK = (
    "A CLI expense logger. Commands: log <amount> <category>, list [--month M], "
    "summary. Persist everything to expenses.json."
)

CORRECT_CLI = """\
import argparse
import json
from pathlib import Path

TASKS_FILE = "tasks.json"


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8")) or []


def save(path: Path, tasks: list[dict]) -> None:
    path.write_text(json.dumps(tasks), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tasks")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("add").add_argument("title")
    sub.add_parser("list").add_argument("--all", action="store_true")
    sub.add_parser("done").add_argument("id", type=int)
    sub.add_parser("remove").add_argument("id", type=int)

    args = parser.parse_args(argv)
    path = Path(TASKS_FILE)
    tasks = load(path)
    if args.command == "add":
        tasks.append({"id": len(tasks) + 1, "title": args.title, "done": False})
        save(path, tasks)
    elif args.command == "list":
        for task in tasks:
            print(f"{task['id']}: {task['title']}")
    elif args.command == "done":
        for task in tasks:
            if task["id"] == args.id:
                task["done"] = True
        save(path, tasks)
    elif args.command == "remove":
        tasks = [task for task in tasks if task["id"] != args.id]
        save(path, tasks)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""

BROKEN_CLI = """\
import argparse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tasks")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("add").add_argument("title")
    sub.add_parser("list")
    sub.add_parser("done").add_argument("id")
    sub.add_parser("remove").add_argument("id")
    parser.parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())
    return tmp_path


def write_project(name: str, entry: str) -> None:
    file_tools.write_file(name, "src/main.py", entry)
    file_tools.write_file(name, "requirements.txt", "pytest>=8.0\n")


class TestParseSpec:
    def test_tracker_commands_storage_and_entry(self):
        spec = acceptance.parse_cli_spec(TRACKER_TASK, ["src/main.py", "README.md"])

        assert spec is not None
        assert spec.entry_module == "src.main"
        assert spec.storage_file == "tasks.json"
        assert [(c.name, c.required, c.flags) for c in spec.commands] == [
            ("add", ("title",), ("priority",)),
            ("list", (), ("all",)),
            ("done", ("id",), ()),
            ("remove", ("id",), ()),
        ]
        assert spec.wants_help is True

    def test_commas_inside_placeholders_do_not_split_commands(self):
        task = "A CLI tool. Commands: add <title> <date>, list, done <id>."

        spec = acceptance.parse_cli_spec(task, ["main.py"])

        assert spec is not None
        assert [c.name for c in spec.commands] == ["add", "list", "done"]
        assert spec.commands[0].required == ("title", "date")

    def test_expense_spec_has_no_title_roundtrip(self):
        spec = acceptance.parse_cli_spec(EXPENSE_TASK, ["src/main.py"])

        assert spec is not None
        assert [c.name for c in spec.commands] == ["log", "list", "summary"]
        assert spec.storage_file == "expenses.json"
        assert spec.wants_help is False

    def test_non_cli_task_returns_none(self):
        task = "Build a FastAPI service with a POST /tasks endpoint and tests."

        assert acceptance.parse_cli_spec(task, ["src/main.py"]) is None

    def test_cli_with_too_few_commands_returns_none(self):
        task = "A CLI tool. Commands: run <file>."

        assert acceptance.parse_cli_spec(task, ["src/main.py"]) is None

    def test_cli_without_a_detected_entry_returns_none(self):
        assert acceptance.parse_cli_spec(TRACKER_TASK, ["README.md", "src/models.py"]) is None

    def test_main_py_is_a_valid_entry(self):
        spec = acceptance.parse_cli_spec(TRACKER_TASK, ["main.py"])

        assert spec is not None and spec.entry_module == "main"


class TestRender:
    def test_renders_a_syntactically_valid_module(self):
        spec = acceptance.parse_cli_spec(TRACKER_TASK, ["src/main.py"])
        assert spec is not None

        content = acceptance.render_acceptance_tests(spec)

        ast.parse(content)
        assert "Entry" not in content  # no stray f-string placeholder
        assert "ENTRY = 'src.main'" in content
        assert "DATA_FILE = 'tasks.json'" in content
        assert "def test_help_lists_every_documented_command" in content
        assert "def test_missing_required_arguments_fail" in content
        assert "def test_create_persists_and_is_listed" in content
        assert "def test_documented_lifecycle" in content
        assert "def test_remove_drops_the_item" in content
        assert str(acceptance.settings.acceptance_test_timeout) in content

    def test_flags_only_create_has_no_id_roundtrip(self):
        spec = acceptance.parse_cli_spec(EXPENSE_TASK, ["src/main.py"])
        assert spec is not None

        content = acceptance.render_acceptance_tests(spec)

        assert "def test_create_persists_and_is_listed" not in content
        assert "def test_documented_lifecycle" not in content
        assert "def test_missing_required_arguments_fail" in content
        assert "expenses.json" in content

    def test_create_with_explicit_id_still_roundtrips(self):
        task = "A CLI store. Commands: add <id> <title>, list, done <id>."
        spec = acceptance.parse_cli_spec(task, ["src/main.py"])
        assert spec is not None

        content = acceptance.render_acceptance_tests(spec)

        assert "def test_create_persists_and_is_listed" in content
        assert "run('add', '1', 'Acceptance alpha', cwd=tmp_path)" in content

    def test_no_help_test_when_the_spec_does_not_use_argparse(self):
        task = "A pipeline CLI. Commands: import <path>, report."
        spec = acceptance.parse_cli_spec(task, ["src/main.py"])
        assert spec is not None

        content = acceptance.render_acceptance_tests(spec)

        assert "def test_help_lists_every_documented_command" not in content
        assert "def test_missing_required_arguments_fail" in content

    def test_generated_path_is_recognised(self):
        assert acceptance.is_generated_test("tests/test_acceptance_spec.py")
        assert acceptance.is_generated_test("demo\\tests\\test_acceptance_spec.py")
        assert not acceptance.is_generated_test("tests/test_cli.py")


class TestAcceptanceSuite:
    """Run the generated suite against a real CLI in the workspace."""

    def run_suite(self, workspace, entry: str) -> subprocess.CompletedProcess:
        write_project("demo", entry)
        spec = acceptance.parse_cli_spec(TRACKER_TASK, ["src/main.py"])
        assert spec is not None
        file_tools.write_file("demo", spec.test_path, acceptance.render_acceptance_tests(spec))

        project = workspace / "demo"
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", spec.test_path],
            cwd=project,
            text=True,
            capture_output=True,
            timeout=120,
        )

    def test_correct_cli_passes_the_generated_suite(self, workspace):
        result = self.run_suite(workspace, CORRECT_CLI)

        assert result.returncode == 0, result.stdout + result.stderr
        assert "passed" in result.stdout

    def test_broken_cli_fails_the_generated_suite(self, workspace):
        result = self.run_suite(workspace, BROKEN_CLI)

        assert result.returncode != 0
        assert "test_create_persists_and_is_listed" in result.stdout
