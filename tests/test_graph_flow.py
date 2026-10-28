"""Deterministic end-to-end graph test: fake LLM + fake sandbox, real files/graph."""

import json
from types import SimpleNamespace

import pytest

from app.agents import nodes
from app.graph.builder import build_graph
from app.tools import file_tools


class FakeLLM:
    """Returns canned JSON depending on which agent prompt it receives."""

    def __init__(self):
        self.coder_calls = 0

    def invoke(self, prompt: str, **kwargs) -> SimpleNamespace:
        if "senior software architect" in prompt:
            payload = {
                "architecture": "FastAPI + pytest",
                "plan": ["build app", "write tests"],
                "file_manifest": [
                    {"path": "src/main.py", "purpose": "app"},
                    {"path": "requirements.txt", "purpose": "deps"},
                    {"path": "tests/test_main.py", "purpose": "tests"},
                ],
            }
        elif "strict code reviewer" in prompt:
            payload = {"passed": True, "feedback": "APPROVE", "issues": []}
        elif "QA engineer" in prompt:
            payload = {"test_path": "tests/test_main.py", "test_content": "", "run_command": "pytest -v"}
        elif "expert Python coder" in prompt:
            self.coder_calls += 1
            file_path = prompt.split("File to create: ", 1)[1].split("\n", 1)[0].strip()
            if file_path == "src/main.py":
                content = "def add(a: int, b: int) -> int:\n    return a + b\n"
            elif file_path == "requirements.txt":
                content = "fastapi>=0.110\npytest>=8.0\n"
            else:
                content = "from src.main import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
            payload = {"path": file_path, "content": content, "explanation": "ok"}
        else:
            payload = {}
        return SimpleNamespace(content=json.dumps(payload))


@pytest.fixture
def fake_env(tmp_path, monkeypatch):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: FakeLLM())
    fake = SimpleNamespace(calls=0)

    def fake_sandbox(project_name: str, command: str, timeout=None, **kwargs) -> dict:
        fake.calls += 1
        if fake.calls == 1:
            # first test run fails on a broken import -> repair loop must engage
            return {
                "exit_code": 1,
                "logs": "ImportError while importing test module tests/test_main.py\ncollecting 0 items / 1 error",
                "success": False,
            }
        return {"exit_code": 0, "logs": "1 passed", "success": True}

    monkeypatch.setattr(nodes, "run_in_sandbox", fake_sandbox)
    return fake


def initial_state(project_name="demo"):
    return {
        "task": "Build a tiny add() app",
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


def test_graph_flow_repair_then_pass(fake_env, tmp_path):
    graph = build_graph()
    final = graph.invoke(initial_state())

    assert final["status"] == "done"
    assert final["tests_passed"] is True
    # first test run failed -> one repair round
    assert final["fix_attempts"] == 1
    assert fake_env.calls == 2
    # repair round rewrote failing files after the scaffold pass
    assert set(final["files"]) == {"src/main.py", "requirements.txt", "tests/test_main.py"}
    assert "add" in final["files"]["src/main.py"]
    # project actually written to the workspace
    project_dir = tmp_path / "demo"
    assert (project_dir / "src" / "main.py").exists()
    assert (project_dir / "tests" / "test_main.py").exists()
    # tester guarantees root imports work
    assert (project_dir / "pytest.ini").read_text().startswith("[pytest]")


def test_graph_flow_all_green_first_time(monkeypatch, tmp_path):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: FakeLLM())

    def fake_sandbox(project_name, command, timeout=None, **kwargs):
        return {"exit_code": 0, "logs": "3 passed", "success": True}

    monkeypatch.setattr(nodes, "run_in_sandbox", fake_sandbox)
    graph = build_graph()
    final = graph.invoke(initial_state())
    assert final["status"] == "done"
    assert final["fix_attempts"] == 0


def test_graph_flow_bounded_when_tests_never_pass(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: FakeLLM())
    monkeypatch.setattr(
        nodes, "run_in_sandbox", lambda *a, **k: {"exit_code": 1, "logs": "always broken", "success": False}
    )
    graph = build_graph()
    final = graph.invoke(initial_state())
    assert final["status"] == "failed"
    assert final["fix_attempts"] == settings.max_iterations


class AlwaysReviseLLM(FakeLLM):
    """Reviewer rejects every file; the per-file revise cap must break the loop."""

    def invoke(self, prompt: str, **kwargs) -> SimpleNamespace:
        if "strict code reviewer" in prompt:
            payload = {"passed": False, "feedback": "REVISE: nitpick", "issues": ["nitpick"]}
            return SimpleNamespace(content=json.dumps(payload))
        return super().invoke(prompt, **kwargs)


def test_graph_flow_revise_cap_stops_review_loop(monkeypatch, tmp_path):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: AlwaysReviseLLM())
    monkeypatch.setattr(
        nodes, "run_in_sandbox", lambda *a, **k: {"exit_code": 0, "logs": "3 passed", "success": True}
    )
    graph = build_graph()
    final = graph.invoke(initial_state())

    assert final["status"] == "done"
    assert final["tests_passed"] is True
    # the cap auto-approved instead of grinding toward the iteration deadman
    assert any("revise limit" in line for line in final["logs"])
    assert final["iteration"] < 12
