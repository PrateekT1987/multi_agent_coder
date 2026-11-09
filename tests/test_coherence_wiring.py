"""Wiring: coherence checks gate generation, review and the pre-sandbox step."""

import json
from types import SimpleNamespace

import pytest

from app.agents import nodes
from app.tools import file_tools


class FakeLLM:
    def __init__(self, payload: dict):
        self.payload = payload
        self.prompts: list[str] = []

    def invoke(self, prompt, stream=False):
        self.prompts.append(prompt)
        return SimpleNamespace(content=json.dumps(self.payload))


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())
    file_tools.write_file(
        "demo", "src/main.py", "TASKS_FILE = 'tasks.json'\n\ndef main(argv=None):\n    return 0\n"
    )
    return "demo"


def base_state(**overrides):
    state = {
        "task": "build it",
        "project_name": "demo",
        "plan": [],
        "architecture": "",
        "file_manifest": [{"path": "tests/test_main.py", "purpose": "tests"}],
        "context": "",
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
        "status": "coding",
        "logs": [],
    }
    state.update(overrides)
    return state


def test_tester_preflight_skips_sandbox_and_queues_the_test(project, monkeypatch):
    file_tools.write_file("demo", "tests/test_main.py", "from src.main import NOPE\n")
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: FakeLLM({}))
    sandbox_calls: list[int] = []
    monkeypatch.setattr(nodes, "run_in_sandbox", lambda *a, **k: sandbox_calls.append(1) or {})

    out = nodes.tester_node(base_state(files={"tests/test_main.py": "x"}))

    assert sandbox_calls == [], "a test that contradicts the API must not reach the sandbox"
    assert out["status"] == "coding"
    assert out["fix_attempts"] == 1
    assert out["fix_queue"][0]["path"] == "tests/test_main.py"
    assert "NOPE" in out["fix_queue"][0]["purpose"]
    assert "Static gates" in out["test_results"]
    assert any("Pre-flight gates" in line for line in out["logs"])


def test_tester_preflight_stops_after_the_repair_budget(project, monkeypatch):
    file_tools.write_file("demo", "tests/test_main.py", "from src.main import NOPE\n")
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: FakeLLM({}))
    monkeypatch.setattr(nodes, "run_in_sandbox", lambda *a, **k: pytest.fail("must not run"))

    out = nodes.tester_node(base_state(files={}, fix_attempts=nodes.settings.max_iterations - 1))

    assert out["status"] == "failed"
    assert out["tests_passed"] is False


def test_reviewer_rejects_api_mismatch_without_an_llm_call(project, monkeypatch):
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: pytest.fail("LLM must not be called"))

    state = base_state(
        current_file={"path": "tests/test_main.py", "content": "from src.main import NOPE\n"},
        files={"tests/test_main.py": "from src.main import NOPE\n"},
    )
    out = nodes.reviewer_node(state)

    assert out["review_passed"] is False
    assert "NOPE" in out["review_feedback"]
    assert any("static gate" in line for line in out["logs"])


def test_reviewer_still_uses_the_llm_for_coherent_tests(project, monkeypatch):
    llm = FakeLLM({"passed": True, "feedback": "APPROVE"})
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: llm)

    content = "from src.main import TASKS_FILE\n\ndef test_x():\n    assert TASKS_FILE\n"
    state = base_state(
        current_file={"path": "tests/test_main.py", "content": content},
        files={"tests/test_main.py": content},
    )
    out = nodes.reviewer_node(state)

    assert out["review_passed"] is True
    assert llm.prompts, "the LLM should review a coherent test"
    assert "TASKS_FILE" in llm.prompts[0], "reviewer prompt carries the real API"


def test_coder_prompt_carries_the_source_api(project, monkeypatch):
    llm = FakeLLM({"path": "tests/test_main.py", "content": "from src.main import TASKS_FILE\n"})
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: llm)

    out = nodes.coder_node(base_state())

    assert llm.prompts
    assert "constants: TASKS_FILE" in llm.prompts[0]
    assert "def main(argv)" in llm.prompts[0]
    assert out["files"]["tests/test_main.py"].startswith("from src.main")


def test_reviewer_rejects_missing_import_in_source(project, monkeypatch):
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: pytest.fail("LLM must not be called"))

    content = "def load_tasks(path):\n    return json.loads(open(path).read())\n"
    out = nodes.reviewer_node(
        base_state(current_file={"path": "src/main.py", "content": content}, files={"src/main.py": content})
    )

    assert out["review_passed"] is False
    assert "json" in out["review_feedback"]


CLI_TASK = (
    "A command-line tool. Commands: add <title>, list. Store everything in tasks.json and use argparse."
)


def test_tester_writes_acceptance_tests_from_the_spec(project, monkeypatch):
    # A complete-enough project so the definition-of-done gate does not block
    # the run before the acceptance tests are exercised.
    file_tools.write_file(
        "demo",
        "src/main.py",
        "TASKS_FILE = 'tasks.json'\n\n"
        "def main(argv=None):\n    return 0\n\n"
        "if __name__ == '__main__':\n    main()\n",
    )
    file_tools.write_file(
        "demo",
        "tests/test_main.py",
        "from src.main import TASKS_FILE\n\ndef test_tasks_file():\n    assert TASKS_FILE\n",
    )
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: FakeLLM({}))
    monkeypatch.setattr(
        nodes,
        "run_in_sandbox",
        lambda *a, **k: {"success": True, "logs": "ok", "exit_code": 0},
    )

    out = nodes.tester_node(base_state(task=CLI_TASK, files={}))

    assert "tests/test_acceptance_spec.py" in out["files"]
    written = file_tools.read_file("demo", "tests/test_acceptance_spec.py")
    assert "ENTRY = 'src.main'" in written
    assert "tasks.json" in written
    assert any("from the spec" in line for line in out["logs"])
    assert out["status"] == "done"


def test_tester_skips_acceptance_for_a_non_cli_task(project, monkeypatch):
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: FakeLLM({}))
    monkeypatch.setattr(
        nodes,
        "run_in_sandbox",
        lambda *a, **k: {"success": True, "logs": "ok", "exit_code": 0},
    )

    out = nodes.tester_node(base_state(task="Build a FastAPI service.", files={}))

    assert "tests/test_acceptance_spec.py" not in out["files"]
    assert "tests/test_acceptance_spec.py" not in file_tools.list_files("demo")


def test_acceptance_failure_targets_the_entry_not_the_generated_test(project):
    file_tools.write_file("demo", "tests/test_acceptance_spec.py", "generated\n")
    file_tools.write_file("demo", "tests/test_cli.py", "from src.main import main\n")

    queue = nodes.build_fix_queue("demo", "FAILED tests/test_acceptance_spec.py::test_help - AssertionError")
    paths = [item["path"] for item in queue]

    assert "src/main.py" in paths
    assert "tests/test_acceptance_spec.py" not in paths


def test_acceptance_repair_purpose_survives_queue_dedupe(project):
    file_tools.write_file("demo", "tests/test_acceptance_spec.py", "generated\n")
    logs = (
        "FAILED tests/test_acceptance_spec.py::test_x - AssertionError\n"
        '  File "/ws/src/main.py", line 3, in main\n'
    )

    queue = nodes.build_fix_queue("demo", logs)
    entry = next(item for item in queue if item["path"] == "src/main.py")

    assert "acceptance" in entry["purpose"]
