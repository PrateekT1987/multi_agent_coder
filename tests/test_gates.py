"""Static security and definition-of-done gates, plus their node wiring."""

import json
from types import SimpleNamespace

import pytest

from app.agents import nodes
from app.core.config import settings
from app.tools import file_tools
from app.tools.coherence import Issue
from app.tools.gates import (
    build_gate_queue,
    check_definition_of_done,
    check_project_gates,
    check_security,
)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())
    return "demo"


def make_project(project: str, files: dict[str, str]) -> None:
    for path, content in files.items():
        file_tools.write_file(project, path, content)


def security_messages(content: str) -> list[str]:
    return [issue.message for issue in check_security("src/thing.py", content)]


# --- security gate -------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "needle"),
    [
        ('eval("1 + 1")', "eval()"),
        ('exec("print(1)")', "exec()"),
        ('os.system("ls")', "os.system()"),
        ('subprocess.run(["ls"], shell=True)', "shell=True"),
        ('asyncio.create_subprocess_shell("ls")', "shell command"),
        ("pickle.loads(blob)", "pickle.loads"),
        ("yaml.load(text)", "safe loader"),
        ("requests.get(url, verify=False)", "TLS"),
        ("tempfile.mktemp()", "mktemp"),
    ],
)
def test_security_flags_dangerous_calls(source, needle):
    assert any(needle in message for message in security_messages(source))


@pytest.mark.parametrize(
    "source",
    [
        'subprocess.run(["ls"], check=True)',
        "yaml.safe_load(text)",
        "yaml.load(text, Loader=yaml.SafeLoader)",
        "requests.get(url, verify=True)",
        "value = 1 + 1",
    ],
)
def test_security_allows_safe_patterns(source):
    assert security_messages(source) == []


def test_security_flags_hardcoded_secret():
    messages = security_messages('API_KEY = "sk-live-1234567890"')
    assert messages and "secret" in messages[0]


@pytest.mark.parametrize(
    "source",
    [
        'API_KEY = os.getenv("API_KEY")',
        'API_KEY = "your-key-here"',
        'API_KEY = "${API_KEY}"',
        'API_KEY = "short"',
    ],
)
def test_security_allows_env_and_placeholders(source):
    assert security_messages(source) == []


def test_security_ignores_unparseable_files():
    assert check_security("src/broken.py", "def broken(:\n") == []


# --- definition of done --------------------------------------------------


ENTRY = "def main(argv=None):\n    return 0\n\nif __name__ == '__main__':\n    main()\n"
TEST = "def test_ok():\n    assert True\n"
README = (
    "# Demo\n\nInstall with pip, then run `demo add <title>` to create a task and "
    "`demo list` to see every task. Data lives in tasks.json.\n"
)


def test_definition_of_done_passes_a_complete_project(workspace):
    make_project(
        workspace,
        {
            "src/main.py": ENTRY,
            "tests/test_main.py": TEST,
            "README.md": README,
            "requirements.txt": "click==8.1.7\n",
            "Dockerfile": "FROM python:3.11-slim\nUSER 1000\n",
        },
    )
    manifest = [
        {"path": "src/main.py"},
        {"path": "tests/test_main.py"},
        {"path": "README.md"},
        {"path": "requirements.txt"},
        {"path": "Dockerfile"},
    ]

    assert check_definition_of_done(workspace, "Build a CLI tool", manifest) == []


def test_definition_of_done_requires_a_test(workspace):
    make_project(workspace, {"src/util.py": "def helper():\n    return 1\n"})

    issues = check_definition_of_done(workspace, "Build a library with tests")

    assert [issue.test_file for issue in issues] == ["tests/test_main.py"]


def test_definition_of_done_requires_a_readme(workspace):
    make_project(workspace, {"src/main.py": ENTRY, "tests/test_main.py": TEST})

    issues = check_definition_of_done(workspace, "Build a tool", [{"path": "README.md"}])

    assert any(issue.test_file == "README.md" and "missing" in issue.message for issue in issues)


def test_definition_of_done_rejects_a_thin_readme(workspace):
    make_project(workspace, {"src/main.py": ENTRY, "tests/test_main.py": TEST, "README.md": "# Demo\n"})

    issues = check_definition_of_done(workspace, "Build a tool", [{"path": "README.md"}])

    assert any(issue.test_file == "README.md" and "too thin" in issue.message for issue in issues)


def test_definition_of_done_checks_the_documented_commands(workspace):
    make_project(
        workspace,
        {
            "src/main.py": ENTRY,
            "tests/test_main.py": TEST,
            "README.md": "# Tool\n\nRun the program with a title and it stores it in tasks.json. " * 3,
        },
    )
    task = "A CLI tool. Commands: add <title>, list."

    issues = check_definition_of_done(workspace, task, [{"path": "README.md"}])

    assert any("add" in issue.message and "list" in issue.message for issue in issues)


def test_definition_of_done_requires_a_dockerfile_when_asked(workspace):
    make_project(workspace, {"src/main.py": ENTRY, "tests/test_main.py": TEST})

    issues = check_definition_of_done(workspace, "Build a CLI and containerize it with Docker")

    assert any(issue.test_file == "Dockerfile" for issue in issues)


def test_definition_of_done_requires_a_declared_dependency_file(workspace):
    make_project(workspace, {"src/main.py": ENTRY, "tests/test_main.py": TEST})

    issues = check_definition_of_done(workspace, "Build a CLI", [{"path": "requirements.txt"}])

    assert any(issue.test_file == "requirements.txt" for issue in issues)


def test_definition_of_done_requires_an_entry_point(workspace):
    make_project(workspace, {"src/util.py": "VALUE = 1\n"})

    issues = check_definition_of_done(workspace, "Build a CLI tool")

    assert any(issue.test_file == "src/main.py" and "entry point" in issue.message for issue in issues)


def test_definition_of_done_rejects_placeholder_markers(workspace):
    make_project(workspace, {"src/util.py": "VALUE = 1  # TODO: finish the parser\n"})

    issues = check_definition_of_done(workspace, "Build a library")

    assert any(issue.test_file == "src/util.py" and "TODO" in issue.message for issue in issues)


def test_project_gates_run_security_and_dod_together(workspace):
    make_project(workspace, {"src/main.py": 'eval("1 + 1")  # TODO: remove\n'})

    issues = check_project_gates(workspace, "Build a CLI tool")

    messages = [issue.message for issue in issues]
    assert any("eval()" in message for message in messages)
    assert any("TODO" in message for message in messages)


def test_project_gates_can_be_disabled(workspace, monkeypatch):
    make_project(workspace, {"src/main.py": 'eval("1 + 1")\n'})
    monkeypatch.setattr(settings, "static_gates", False)

    assert check_project_gates(workspace, "Build a CLI tool") == []


def test_gate_queue_merges_by_path_and_limits_the_purpose():
    issues = [
        Issue("src/main.py", "bad thing one"),
        Issue("src/main.py", "bad thing two"),
        Issue("src/main.py", "bad thing three"),
        Issue("src/main.py", "bad thing four"),
        Issue("README.md", "document it"),
    ]

    queue = build_gate_queue(issues)

    assert [item["path"] for item in queue] == ["src/main.py", "README.md"]
    assert "bad thing one" in queue[0]["purpose"]
    assert "bad thing three" in queue[0]["purpose"]
    assert "bad thing four" not in queue[0]["purpose"]
    assert len(queue[0]["purpose"]) <= 500


# --- node wiring ---------------------------------------------------------


class FakeLLM:
    def __init__(self, payload: dict):
        self.payload = payload
        self.prompts: list[str] = []

    def invoke(self, prompt, stream=False):
        self.prompts.append(prompt)
        return SimpleNamespace(content=json.dumps(self.payload))


def base_state(**overrides):
    state = {
        "task": "build it",
        "project_name": "demo",
        "plan": [],
        "architecture": "",
        "file_manifest": [],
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


def test_planner_prompt_carries_the_skill_cards(workspace, monkeypatch):
    llm = FakeLLM(
        {
            "architecture": "FastAPI",
            "plan": ["one"],
            "file_manifest": [{"path": "src/main.py", "purpose": "entry"}],
        }
    )
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: llm)

    out = nodes.planner_node(base_state())

    assert "Write the spec before the code" in llm.prompts[0]
    assert any("skills:" in line for line in out["logs"])


def test_coder_prompt_carries_the_skill_cards(workspace, monkeypatch):
    llm = FakeLLM({"path": "src/main.py", "content": "VALUE = 1\n"})
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: llm)

    nodes.coder_node(base_state(file_manifest=[{"path": "src/main.py", "purpose": "entry"}]))

    assert "Build one thin, complete slice" in llm.prompts[0]
    assert "Treat every input as untrusted" in llm.prompts[0]


def test_reviewer_prompt_carries_the_skill_cards(workspace, monkeypatch):
    llm = FakeLLM({"passed": True, "feedback": "APPROVE"})
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: llm)

    nodes.reviewer_node(base_state(current_file={"path": "src/main.py", "content": "VALUE = 1\n"}))

    assert "Review the change across five axes" in llm.prompts[0]
    assert "Treat every input as untrusted" in llm.prompts[0]


def test_tester_prompt_carries_the_skill_cards(workspace, monkeypatch):
    llm = FakeLLM({})
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: llm)
    monkeypatch.setattr(
        nodes, "run_in_sandbox", lambda *a, **k: {"success": True, "logs": "ok", "exit_code": 0}
    )

    nodes.tester_node(base_state(task="Build a function that adds numbers."))

    assert "Tests are proof, not decoration" in llm.prompts[0]


def test_reviewer_rejects_eval_without_calling_the_llm(workspace, monkeypatch):
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: pytest.fail("LLM must not be called"))
    content = 'eval("1 + 1")\n'

    out = nodes.reviewer_node(base_state(current_file={"path": "src/main.py", "content": content}))

    assert out["review_passed"] is False
    assert "eval" in out["review_feedback"]
    assert any("static gate" in line for line in out["logs"])


def test_missing_readme_blocks_the_sandbox_and_queues_the_file(workspace, monkeypatch):
    make_project(workspace, {"src/main.py": ENTRY, "tests/test_main.py": TEST})
    monkeypatch.setattr(nodes, "get_llm", lambda **kwargs: FakeLLM({}))
    monkeypatch.setattr(nodes, "run_in_sandbox", lambda *a, **k: pytest.fail("sandbox must not run"))

    out = nodes.tester_node(
        base_state(
            task="A CLI tool. Commands: add <title>, list.",
            file_manifest=[{"path": "README.md"}, {"path": "tests/test_main.py"}],
        )
    )

    assert out["status"] == "coding"
    assert out["tests_passed"] is False
    assert any(item["path"] == "README.md" for item in out["fix_queue"])
    assert any("Pre-flight gates" in line for line in out["logs"])
