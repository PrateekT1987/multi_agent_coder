"""AST coherence checks between generated tests and generated source."""

import pytest

from app.tools import coherence, file_tools

MODELS = """
TASKS_FILE = "tasks.json"

class Task:
    def __init__(self, id, title):
        self.id = id
        self.title = title

class TaskStore:
    def add(self, title):
        return title

def parse_priority(value: str) -> str:
    return value or "medium"
"""

MAIN = """
from src.models import Task

def load_tasks(path: str = "tasks.json") -> list:
    return []

def main(argv=None):
    return 0
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())
    file_tools.write_file("demo", "src/models.py", MODELS)
    file_tools.write_file("demo", "src/main.py", MAIN)
    return "demo"


def test_api_summary_lists_real_surface(project):
    summary = coherence.api_summary(project)
    assert "TASKS_FILE" in summary
    assert "class TaskStore" in summary and "add" in summary
    assert "def load_tasks(path)" in summary
    assert "def main(argv)" in summary


def test_valid_test_has_no_issues(project):
    test = """
from src.main import load_tasks, main
from src.models import TaskStore, parse_priority

def test_ok(tmp_path):
    assert load_tasks(str(tmp_path / "t.json")) == []
    assert parse_priority("high") == "high"
    assert main([]) == 0
    assert TaskStore().add("x") == "x"
"""
    assert coherence.check_test_source("tests/test_ok.py", test, coherence.scan_project(project)) == []


def test_import_of_missing_name_is_reported_with_suggestion(project):
    content = "from src.main import TASKS_FILE\n\ndef test_x():\n    assert TASKS_FILE\n"
    issues = coherence.check_test_file(project, "tests/test_x.py", content)

    assert len(issues) == 1
    assert "TASKS_FILE" in issues[0].message
    assert "src/main.py" in issues[0].related


def test_patch_target_must_exist(project):
    test = """
from unittest import mock

def test_patch():
    with mock.patch("src.main.NO_SUCH_CONSTANT"):
        pass
"""
    issues = coherence.check_test_file(project, "tests/test_x.py", test)

    assert issues
    assert "NO_SUCH_CONSTANT" in issues[0].message


def test_too_many_positional_arguments(project):
    test = "from src.models import parse_priority\n\nparse_priority('a', 'b')\n"

    issues = coherence.check_test_file(project, "tests/test_x.py", test)

    assert issues and "positional" in issues[0].message


def test_unknown_keyword_argument(project):
    test = "from src.models import parse_priority\n\nparse_priority('a', colour='red')\n"

    issues = coherence.check_test_file(project, "tests/test_x.py", test)

    assert issues and "colour" in issues[0].message


def test_missing_required_argument(project):
    test = "from src.models import parse_priority\n\nparse_priority()\n"

    issues = coherence.check_test_file(project, "tests/test_x.py", test)

    assert issues and "too few arguments" in issues[0].message


def test_missing_project_module_is_reported(project):
    modules = coherence.scan_project(project)

    issues = coherence.check_test_source("tests/test_x.py", "from src.helpers import thing\n", modules)

    assert issues and "src.helpers" in issues[0].message


def test_missing_module_is_lenient_while_scaffolding(project):
    # The reviewer must not reject a test whose module simply is not written yet.
    content = "from src.helpers import thing\n\ndef test_x():\n    assert thing\n"
    assert coherence.check_test_file(project, "tests/test_x.py", content) == []


def test_namespace_package_import_is_understood(project):
    good = "from src import models\n\ndef test_x():\n    assert models.TASKS_FILE\n"
    bad = "from src import models\n\ndef test_x():\n    assert models.NOPE\n"

    assert coherence.check_test_file(project, "tests/test_ok.py", good) == []
    issues = coherence.check_test_file(project, "tests/test_bad.py", bad)
    assert issues and "models.NOPE" in issues[0].message


def test_imported_class_attribute_is_not_module_access(project):
    # `Priority.MEDIUM` is an enum member, not an attribute of src.models.
    file_tools.write_file(
        "demo",
        "src/models.py",
        "from enum import Enum\n\nclass Priority(Enum):\n    LOW = 'low'\n    MEDIUM = 'medium'\n",
    )
    test = (
        "from src.models import Priority\n\n"
        "def test_priority():\n"
        "    assert Priority.MEDIUM.value == 'medium'\n"
    )

    assert coherence.check_test_file(project, "tests/test_x.py", test) == []


def test_imported_function_call_is_still_checked(project):
    # Bindings must not become so lenient that real arity bugs slip through.
    file_tools.write_file("demo", "src/models.py", "def parse_priority(value):\n    return value\n")
    test = "from src.models import parse_priority\n\nparse_priority('a', 'b')\n"

    issues = coherence.check_test_file(project, "tests/test_x.py", test)

    assert issues and "positional" in issues[0].message


def test_syntax_error_is_reported(project):
    issues = coherence.check_test_file(project, "tests/test_x.py", "def broken(:\n")

    assert issues and issues[0].message.startswith("syntax error at line 1")


def test_check_project_aggregates_and_dedupes(project):
    file_tools.write_file("demo", "tests/test_a.py", "from src.main import NOPE\n")
    file_tools.write_file("demo", "tests/test_b.py", "from src.main import NOPE\n")

    issues = coherence.check_project(project)
    import_issues = [issue for issue in issues if "NOPE" in issue.message]

    assert len(import_issues) == 2
    assert {i.test_file for i in import_issues} == {"tests/test_a.py", "tests/test_b.py"}


def test_third_party_imports_are_ignored(project):
    test = (
        "import pytest\nfrom pathlib import Path\nfrom src.main import main\n\n"
        "def test_x():\n    assert Path('.') and pytest and main([]) == 0\n"
    )

    assert coherence.check_test_file(project, "tests/test_x.py", test) == []


def test_undefined_global_is_reported(project):
    test = "def test_x():\n    assert json.dumps({}) == '{}'\n"

    issues = coherence.check_test_file(project, "tests/test_x.py", test)

    assert issues and "json" in issues[0].message


def test_locals_fixtures_and_builtins_are_not_undefined(project):
    test = (
        "import json\n"
        "from src.main import load_tasks\n\n"
        "def test_x(tmp_path, monkeypatch):\n"
        "    value = json.dumps({'a': 1})\n"
        "    rows = [item for item in [1, 2]]\n"
        "    assert open(__file__) or value or rows or load_tasks(str(tmp_path))\n"
    )

    assert coherence.check_test_file(project, "tests/test_ok.py", test) == []


def test_source_file_missing_import_is_reported(project):
    issues = coherence.check_source_file("src/main.py", "def main():\n    return json.dumps({'ok': True})\n")
    assert issues and "json" in issues[0].message

    assert (
        coherence.check_source_file("src/main.py", "import json\n\ndef main():\n    return json.dumps({})\n")
        == []
    )


def test_test_file_without_tests_is_rejected(project):
    content = "from src.main import main\n\ndef helper():\n    assert main([]) == 0\n"

    issues = coherence.check_test_file(project, "tests/test_x.py", content)

    assert any("defines no test_" in issue.message for issue in issues)


def test_test_file_without_assertions_is_rejected(project):
    content = "from src.main import main\n\ndef test_x():\n    main([])\n"

    issues = coherence.check_test_file(project, "tests/test_x.py", content)

    assert any("no assertions" in issue.message for issue in issues)


def test_constant_only_assertions_are_rejected(project):
    content = "from src.main import main\n\ndef test_x():\n    main([])\n    assert True\n"

    issues = coherence.check_test_file(project, "tests/test_x.py", content)

    assert any("constant" in issue.message for issue in issues)


def test_test_file_that_never_imports_the_project_is_rejected(project):
    issues = coherence.check_test_file(project, "tests/test_x.py", "def test_x():\n    assert 1 == 2\n")

    assert any("does not import project code" in issue.message for issue in issues)


def test_generated_acceptance_file_bypasses_design_checks(project):
    from app.tools.acceptance import ACCEPTANCE_TEST_PATH

    content = "import subprocess\n\nsubprocess.run(['true'])\n"
    file_tools.write_file("demo", ACCEPTANCE_TEST_PATH, content)

    assert coherence.check_test_file(project, ACCEPTANCE_TEST_PATH, content) == []
    assert coherence.check_project(project) == []


def test_an_empty_test_function_is_rejected_even_when_others_assert(project):
    content = (
        "from src.main import main\n\n"
        "def test_good():\n"
        "    assert main([]) == 0\n\n"
        "def test_empty():\n"
        "    main([])\n"
    )

    issues = coherence.check_test_file(project, "tests/test_x.py", content)

    assert any("test_empty has no assertions" in issue.message for issue in issues)
    assert not any("test_good has no assertions" in issue.message for issue in issues)
