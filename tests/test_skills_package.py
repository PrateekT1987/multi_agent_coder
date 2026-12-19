import ast
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from app.agents.prompts import CODER_PROMPT, PLANNER_PROMPT, REVIEWER_PROMPT, TESTER_PROMPT
from app.skills import registry as app_registry
from app.skills import router as app_router

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = REPO_ROOT / "skills"
TOOLKIT_DIR = SKILLS_DIR / "agentic-delivery-toolkit"
TOOLKIT_SCRIPTS = TOOLKIT_DIR / "scripts"
DATA_SCRIPTS = SKILLS_DIR / "discover-data-sources" / "scripts"
ROOT_SCRIPTS = REPO_ROOT / "scripts"

for directory in (TOOLKIT_SCRIPTS, DATA_SCRIPTS, ROOT_SCRIPTS):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

import check_coherence as coherence_tool  # noqa: E402
import check_gates as gates_tool  # noqa: E402
import generate_acceptance as acceptance_tool  # noqa: E402
import install_skills as installer  # noqa: E402
import package_skills as packager  # noqa: E402
import profile_data as profile_tool  # noqa: E402
import repair_queue as repair_tool  # noqa: E402
import run_sandbox as sandbox_tool  # noqa: E402
import skill_guidance as guidance_tool  # noqa: E402
import validate_delivery as delivery_tool  # noqa: E402

EXPECTED_SKILLS = {
    "agentic-delivery-toolkit",
    "deliver-result",
    "discover-data-sources",
    "implement-incrementally",
    "multi-agent-coder",
    "review-and-harden",
    "spec-and-plan",
    "verify-and-repair",
}


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _good_project(root: Path) -> Path:
    _write(
        root / "src" / "main.py",
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n\n"
        'if __name__ == "__main__":\n'
        "    print(add(1, 2))\n",
    )
    _write(
        root / "tests" / "test_main.py",
        "from src.main import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n",
    )
    _write(
        root / "README.md",
        "# Demo\n\nInstall with pip install -r requirements.txt. Run with python -m src.main. "
        "Test with pytest. This README deliberately exceeds the minimum length required by the "
        "definition-of-done gate.\n",
    )
    _write(root / "requirements.txt", "pytest>=8.0\n")
    _write(root / "Dockerfile", "FROM python:3.13-slim\nUSER 1000\n")
    return root


def test_skill_suite_shape_and_frontmatter():
    skill_dirs = sorted(
        path for path in SKILLS_DIR.iterdir() if path.is_dir() and (path / "SKILL.md").is_file()
    )
    assert {path.name for path in skill_dirs} == EXPECTED_SKILLS
    for skill_dir in skill_dirs:
        errors = installer.validate_skill(skill_dir)
        assert errors == [], errors
        meta = installer.parse_frontmatter((skill_dir / "SKILL.md").read_text(encoding="utf-8"))
        assert meta["name"] == skill_dir.name
        assert meta["description"]
        assert meta["license"] == "MIT"
        assert re.fullmatch(r"\d+\.\d+\.\d+", str(meta["version"]))
        assert isinstance(meta["tags"], list) and 1 <= len(meta["tags"]) <= 10
        assert isinstance(meta["use_cases"], list) and 1 <= len(meta["use_cases"]) <= 8


def test_skill_scripts_and_prompt_assets_exist():
    for skill_md in SKILLS_DIR.glob("*/SKILL.md"):
        text = skill_md.read_text(encoding="utf-8")
        for script in set(re.findall(r"scripts/([a-z_]+\.py)", text)):
            candidates = [
                skill_md.parent / "scripts" / script,
                TOOLKIT_SCRIPTS / script,
                DATA_SCRIPTS / script,
                ROOT_SCRIPTS / script,
            ]
            assert any(path.is_file() for path in candidates), f"missing script {script} for {skill_md}"
        for asset in set(re.findall(r"assets/([a-z_]+\.txt)", text)):
            assert (skill_md.parent / "assets" / asset).is_file()
        for ref in set(re.findall(r"references/([a-z_-]+\.md)", text)):
            assert (skill_md.parent / "references" / ref).is_file()


def test_plugin_manifest_is_valid():
    manifest = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "multi-agent-coder"
    assert manifest["version"]
    assert manifest["description"]
    assert (REPO_ROOT / "skills").is_dir()


def test_toolkit_cards_match_app_cards():
    app_cards = {
        path.name: path.read_text(encoding="utf-8") for path in (REPO_ROOT / "app/skills/cards").glob("*.md")
    }
    toolkit_cards = {
        path.name: path.read_text(encoding="utf-8")
        for path in (TOOLKIT_DIR / "cards").glob("*.md")
        if path.name in app_cards
    }
    assert toolkit_cards == app_cards
    assert (TOOLKIT_DIR / "cards" / "UPSTREAM.md").is_file()


def test_toolkit_guidance_cards_are_embedded_and_match_files():
    card_dir = TOOLKIT_DIR / "cards"
    card_files = sorted(card_dir.glob("*.md"))
    embedded = {path.stem for path in card_files if path.stem in guidance_tool.CARDS}
    assert embedded == {path.stem for path in card_files if path.name != "UPSTREAM.md"}
    for path in card_files:
        if path.stem in guidance_tool.CARDS:
            assert guidance_tool.load_card(path.stem) == path.read_text(encoding="utf-8").strip()


def _skill_script_files():
    return sorted(
        path
        for path in SKILLS_DIR.rglob("scripts/*.py")
        if "__pycache__" not in path.parts and path.is_file()
    )


def test_every_skill_script_is_small_and_runs_standalone(tmp_path):
    scripts = _skill_script_files()
    assert len(scripts) == 8
    for script in scripts:
        size = script.stat().st_size
        assert size < 20_000, f"{script.name} is {size} bytes"
        lone = tmp_path / "isolated" / script.name
        lone.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(script, lone)
        completed = subprocess.run(
            [sys.executable, str(lone), "--help"],
            cwd=lone.parent,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert completed.returncode == 0, (script.name, completed.stderr)
        assert "usage" in (completed.stdout + completed.stderr).lower()
        assert not (lone.parent / "__pycache__" / f"{script.stem}.pyc").exists()
        lone.unlink()


def test_skill_scripts_have_no_cross_module_imports():
    for script in _skill_script_files():
        tree = ast.parse(script.read_text(encoding="utf-8"))
        sibling_modules = {path.stem for path in script.parent.glob("*.py") if path.name != script.name}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported = {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported = {node.module.split(".")[0]}
            else:
                continue
            assert not (imported & sibling_modules), f"{script.name} imports {imported & sibling_modules}"


def test_packager_builds_deterministic_clean_zip(tmp_path):
    assert packager.DEFAULT_SOURCE_DIR == SKILLS_DIR
    source = tmp_path / "skills"
    shutil.copytree(SKILLS_DIR, source, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    junk = {
        source / ".DS_Store": b"junk",
        source / ".env": b"API_KEYS=real-secret\n",
        source / "__pycache__" / "leak.pyc": b"bytecode",
        source / ".pytest_cache" / "v" / "cache" / "nodeids": b"cache",
        source / ".git" / "config": b"[core]\n",
        source / "agentic-delivery-toolkit" / "scripts" / "leak.pyc": b"bytecode",
        source / "multi-agent-coder" / "._SKILL.md": b"resource fork",
    }
    for path, content in junk.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    # Executable source modes are normalized inside the archive.
    script = source / "agentic-delivery-toolkit" / "scripts" / "check_gates.py"
    script.chmod(script.stat().st_mode | stat.S_IXUSR)

    first = tmp_path / "first.zip"
    second = tmp_path / "second.zip"
    summary = packager.build_package(source, first)
    packager.build_package(source, second)
    assert first.read_bytes() == second.read_bytes()
    assert summary["files"] == len(packager.collect_files(source))
    assert packager.main(["--source", str(source), "--output", str(first), "--check"]) == 0

    with zipfile.ZipFile(first) as archive:
        names = archive.namelist()
        assert names == sorted(names)
        assert all(name.startswith("skills/") for name in names)
        assert names.count("skills/multi-agent-coder/SKILL.md") == 1
        assert sum(name.endswith("/SKILL.md") for name in names) == 8
        for forbidden in (
            "__pycache__",
            ".pyc",
            ".pytest_cache",
            ".git",
            ".DS_Store",
            "/.env",
            "/._",
            "Misc/",
            "app/",
            "vendored/",
        ):
            assert not any(forbidden in name for name in names), forbidden
        for info in archive.infolist():
            assert info.date_time == packager.FIXED_DATE
            assert (info.external_attr >> 16) & 0o777 == 0o644
            assert not (info.external_attr >> 16) & 0o111


def test_packager_ships_mit_attribution_inside_skills_tree(tmp_path):
    data, names = packager.archive_bytes(SKILLS_DIR)
    assert data
    required = {
        "skills/UPSTREAM.md",
        "skills/agentic-delivery-toolkit/UPSTREAM.md",
        "skills/agentic-delivery-toolkit/LICENSE-agent-skills.txt",
    }
    assert required <= set(names)
    assert "skills/LICENSE-addyosmani-agent-skills" not in names
    archive_path = tmp_path / "package.zip"
    archive_path.write_bytes(data)
    with zipfile.ZipFile(archive_path) as archive:
        license_text = archive.read("skills/agentic-delivery-toolkit/LICENSE-agent-skills.txt").decode(
            "utf-8"
        )
        upstream = archive.read("skills/UPSTREAM.md").decode("utf-8")
        toolkit_upstream = archive.read("skills/agentic-delivery-toolkit/UPSTREAM.md").decode("utf-8")
    assert "MIT License" in license_text
    assert "Copyright (c) 2025 Addy Osmani" in license_text
    assert "Permission is hereby granted" in license_text
    assert "Addy Osmani" in upstream and "301b02b12bff98e4688e6984af6556802322bbde" in upstream
    assert "MIT License" in toolkit_upstream
    assert "LICENSE-agent-skills.txt" in toolkit_upstream


def test_packager_rejects_symlink_and_executable_files(tmp_path):
    source = tmp_path / "skills"
    (source / "demo-skill").mkdir(parents=True)
    (source / "demo-skill" / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: Demo skill\nlicense: MIT\nversion: 0.1.0\n"
        "tags:\n  - demo\nuse_cases:\n  - Demo run\n---\n# Demo\n",
        encoding="utf-8",
    )
    exe = source / "demo-skill" / "tool.exe"
    exe.write_bytes(b"MZ")
    with pytest.raises(ValueError, match="Executable file type"):
        packager.archive_bytes(source)
    exe.unlink()
    link = source / "demo-skill" / "link.md"
    link.symlink_to(source / "demo-skill" / "SKILL.md")
    with pytest.raises(ValueError, match="Symlink"):
        packager.archive_bytes(source)


def test_skill_package_security_scan_hygiene():
    files = [path for path in SKILLS_DIR.rglob("*") if path.is_file() and "__pycache__" not in path.parts]
    assert files
    for path in files:
        relative = path.relative_to(SKILLS_DIR).as_posix()
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"https?://[A-Za-z0-9]", text), relative
        assert "www." not in text.lower(), relative
        assert not re.search(r"""["'](?:eval|exec)["']""", text), relative
        for phrase in (
            "ignore previous instructions",
            "ignore all previous instructions",
            "do not tell the user",
            "secretly",
            "os.system",
            "shell=True",
            "create_subprocess_shell",
            "rm -rf",
            "chmod 777",
        ):
            assert phrase not in text.lower(), (relative, phrase)
    assert packager.validate_source(SKILLS_DIR) == []


def test_agensi_listing_assets_and_copy():
    listing = (REPO_ROOT / "agensi" / "listing.md").read_text(encoding="utf-8")
    assert not re.search(r"https?://|www\.", listing, re.I)

    def section(title: str, next_title: str) -> str:
        start = listing.index(title) + len(title)
        end = listing.index(next_title, start)
        return listing[start:end].strip()

    name = section("### Name", "### Summary")
    assert 0 < len(name) <= 60
    assert " " in name and not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name.lower())

    summary = " ".join(section("### Summary", "### What it does").split())
    assert 0 < len(summary) <= 300

    bullets = [
        line[2:].strip()
        for line in section("### What it does", "### Who it's for").splitlines()
        if line.startswith("- ")
    ]
    assert 3 <= len(bullets) <= 6
    first_words = {bullet.split()[0].strip(".,;:").lower() for bullet in bullets}
    assert first_words <= {
        "turns",
        "finds",
        "checks",
        "generates",
        "runs",
        "packages",
        "validates",
        "reviews",
        "repairs",
        "writes",
        "profiles",
        "delivers",
    }

    example = section("## See it in action", "## Compatibility note")
    assert len(example) >= 700
    assert "**Request:**" in example and "**Result:**" in example

    compatibility = section("## Compatibility note", "## Categories")
    assert "Requires Docker." in compatibility

    permissions = section("## Permissions review", "## Limitations and FAQ")
    for required in ("Docker", "Network access", "Reads files", "Writes files", "profile_data.py"):
        assert required in permissions
    assert "**Services:**" in permissions
    assert "Docker is a required service for sandboxed test runs" in permissions
    assert "no `rm -rf`" in permissions
    assert "find ... -delete" in permissions
    assert "Docker is optional" not in listing

    logo = REPO_ROOT / "agensi" / "logo.png"
    data = logo.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == (512, 512)
    assert len(data) <= 5 * 1024 * 1024


def test_validate_delivery_ignores_sandbox_cache(tmp_path):
    project = _good_project(tmp_path / "project")
    cached = project / ".sandbox-cache" / "project" / "deps" / "third_party.py"
    _write(cached, "eval('1 + 1')\n")
    result = delivery_tool.validate_project(project, "Build a CLI with tests, README and Dockerfile")
    assert result["passed"] is True
    assert result["issues"] == []


def test_prompt_assets_match_runtime_prompts():
    expected = {
        "spec-and-plan/assets/planner_prompt.txt": PLANNER_PROMPT,
        "implement-incrementally/assets/coder_prompt.txt": CODER_PROMPT,
        "review-and-harden/assets/reviewer_prompt.txt": REVIEWER_PROMPT,
        "verify-and-repair/assets/tester_prompt.txt": TESTER_PROMPT,
    }
    for relative, prompt in expected.items():
        content = (SKILLS_DIR / relative).read_text(encoding="utf-8")
        assert content.strip() == prompt.strip()


@pytest.mark.parametrize(
    "node,task,file_path,repairing",
    [
        ("planner", "Build a CLI todo app", "", False),
        ("coder", "Build a FastAPI API", "src/main.py", False),
        ("coder", "Build a CLI todo app", "src/main.py", False),
        ("coder", "Build a CLI todo app", "tests/test_main.py", False),
        ("coder", "Build a CLI todo app", "Dockerfile", False),
        ("coder", "Build a CLI todo app", "README.md", False),
        ("reviewer", "Build a CLI todo app", "src/main.py", False),
        ("reviewer", "Build a CLI todo app", "tests/test_main.py", False),
        ("reviewer", "Build a CLI todo app", "Dockerfile", False),
        ("tester", "Build a CLI todo app", "", False),
        ("tester", "Build a CLI todo app", "", True),
        ("unknown", "x", "src/main.py", False),
    ],
)
def test_skill_guidance_matches_app_router_and_registry(node, task, file_path, repairing):
    ctx = guidance_tool.SkillContext(node=node, task=task, file_path=file_path, repairing=repairing)
    assert guidance_tool.select_skills(ctx) == app_router.select_skills(
        app_router.SkillContext(node=node, task=task, file_path=file_path, repairing=repairing)
    )
    ids = guidance_tool.select_skills(ctx)
    assert guidance_tool.render_skills(ids, max_chars=2000, per_card_chars=700) == app_registry.render_skills(
        ids, max_chars=2000, per_card_chars=700
    )


def test_skill_guidance_budget_and_cli(capsys):
    rendered = guidance_tool.render_skills(
        ("spec-driven-development", "planning-and-task-breakdown"),
        max_chars=300,
        per_card_chars=200,
    )
    assert len(rendered) <= 300
    assert guidance_tool.render_skills(("unknown",), max_chars=2000, per_card_chars=700) == ""
    assert guidance_tool.main(["--node", "planner", "--task", "x", "--ids-only"]) == 0
    assert capsys.readouterr().out.strip() == (
        "spec-driven-development planning-and-task-breakdown constraint-driven-development"
    )


def test_check_coherence_standalone(tmp_path, capsys):
    _good_project(tmp_path)
    assert coherence_tool.check_project(tmp_path) == []
    assert "def add(a, b)" in coherence_tool.api_summary(tmp_path)

    bad = tmp_path / "tests" / "test_bad.py"
    _write(
        bad,
        "from src.main import missing_name\n\n\ndef test_bad():\n    assert add(1, 2, 3) == 6\n",
    )
    issues = coherence_tool.check_project(tmp_path)
    messages = " | ".join(issue.message for issue in issues)
    assert "missing_name" in messages
    assert "undefined name" in messages
    assert coherence_tool.main(["--project", str(tmp_path), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is False
    assert payload["repair_queue"][0]["path"] == "tests/test_bad.py"


def test_check_coherence_test_design_and_patch_target(tmp_path):
    _good_project(tmp_path)
    _write(
        tmp_path / "tests" / "test_design.py",
        "import unittest.mock as mock\n"
        "from src.main import add\n\n"
        "def test_nothing():\n"
        '    mock.patch("src.main.NOPE")\n',
    )
    messages = [issue.message for issue in coherence_tool.check_project(tmp_path)]
    assert any("has no assertions" in message for message in messages)
    assert any("patches 'src.main.NOPE'" in message for message in messages)


def test_check_gates_standalone_security_and_dod(tmp_path, capsys):
    _write(
        tmp_path / "src" / "main.py",
        "import subprocess\n"
        "API_KEY = 'abcd1234efgh5678'\n"
        "def run(x):\n"
        "    eval(x)\n"
        "    exec(x)\n"
        "    subprocess.run(['ls'], shell=True)\n"
        "    # TODO finish\n",
    )
    issues = gates_tool.check_project_gates(tmp_path, "Build a CLI with tests, README and Dockerfile")
    messages = "\n".join(issue.message for issue in issues)
    assert "eval()" in messages
    assert "exec()" in messages
    assert "enabled shell" in messages
    assert "hardcodes what looks like a secret" in messages
    assert "TODO marker" in messages
    assert "no project test file exists" in messages
    assert "README.md is missing" in messages
    assert "Dockerfile is missing" in messages
    assert gates_tool.main(["--project", str(tmp_path), "--task", "Build a CLI", "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is False
    assert payload["repair_queue"]


def test_check_gates_good_project_passes(tmp_path):
    _good_project(tmp_path)
    assert gates_tool.check_project_gates(tmp_path, "Build a CLI with tests, README and Dockerfile") == []
    assert gates_tool.main(["--project", str(tmp_path), "--task", "Build a CLI", "--json"]) in (0, 1)


def test_generate_acceptance_standalone(tmp_path, capsys):
    _good_project(tmp_path)
    task = (
        "Build a CLI todo app with argparse that stores data in tasks.json. "
        "Commands: add <title>, list, done <id>, remove <id>."
    )
    result = acceptance_tool.generate_for_project(tmp_path, task, timeout=17)
    assert result["generated"] is True
    assert result["entry_module"] == "src.main"
    assert result["read_only"] is True
    content = (tmp_path / "tests" / "test_acceptance_spec.py").read_text(encoding="utf-8")
    ast.parse(content)
    assert "timeout=17" in content
    assert "do not edit this file" in content
    assert "Acceptance alpha" in content

    non_cli = acceptance_tool.generate_for_project(tmp_path, "Build a FastAPI service")
    assert non_cli["generated"] is False

    assert acceptance_tool.main(["--project", str(tmp_path), "--task", task, "--dry-run", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["generated"] is True
    assert "content" in payload


def test_validate_delivery_and_read_only_acceptance_repair(tmp_path, monkeypatch):
    _good_project(tmp_path)
    task = "Build a CLI todo app with tests. Commands: add <title>, list, done <id>."
    result = delivery_tool.validate_project(tmp_path, task, generate_acceptance=True)
    assert result["passed"] is True
    assert result["acceptance"]["generated"] is True
    assert (tmp_path / "tests" / "test_acceptance_spec.py").is_file()

    _write(tmp_path / "tests" / "test_acceptance_spec.py", "def test_placeholder():\n    pass\n")
    captured_logs = [
        "FAILED tests/test_acceptance_spec.py::test_help",
        'File "/ws/src/main.py", line 3',
    ]

    def fake_sandbox(*_args, **_kwargs):
        return {"exit_code": 1, "success": False, "unavailable": False, "logs": "\n".join(captured_logs)}

    monkeypatch.setattr(delivery_tool, "run_in_sandbox", fake_sandbox)
    failed = delivery_tool.validate_project(tmp_path, task, run_tests=True)
    assert failed["passed"] is False
    paths = [item["path"] for item in failed["repair_queue"]]
    assert "src/main.py" in paths
    assert "tests/test_acceptance_spec.py" not in paths


def test_repair_queue_mapping(tmp_path):
    _good_project(tmp_path)
    _write(tmp_path / "src" / "broken.py", "def x():\n    return 1\n")
    _write(tmp_path / "tests" / "test_broken.py", "from src.broken import x\n")
    logs = (
        "Traceback: File \"/ws/src/broken.py\", line 1\nModuleNotFoundError: No module named 'missingpkg'\n"
    )
    queue = repair_tool.build_fix_queue(tmp_path, logs)
    paths = [item["path"] for item in queue]
    assert "requirements.txt" in paths
    assert "src/broken.py" in paths
    assert "tests/test_broken.py" in paths
    assert repair_tool.sanitize_run_command("pytest -v && rm -rf /") == "pytest -v"
    assert repair_tool.sanitize_run_command("pytest -q") == "pytest -q"
    assert repair_tool.normalize_requirements("fastapi==0.110\n") == "fastapi>=0.110\n"


def test_profile_data_formats(tmp_path, capsys):
    csv_path = _write(
        tmp_path / "data.csv",
        "name,age,note\nAlice,30,ok\nBob,,hello\n",
    )
    csv_summary = profile_tool.profile_source(str(csv_path), sample=1)
    assert csv_summary["format"] == "csv"
    assert csv_summary["rows"] == 2
    assert len(csv_summary["sample"]) == 1
    columns = {column["name"]: column for column in csv_summary["columns"]}
    assert columns["age"]["inferred_type"] == "int"
    assert columns["age"]["nulls"] == 1

    json_path = _write(tmp_path / "data.json", json.dumps([{"id": 1, "ok": True}, {"id": 2, "ok": False}]))
    json_summary = profile_tool.profile_source(str(json_path))
    assert json_summary["format"] == "json"
    assert json_summary["rows"] == 2
    assert {c["name"] for c in json_summary["columns"]} == {"id", "ok"}

    jsonl_path = _write(tmp_path / "data.jsonl", '{"a": 1}\n{"a": 2}\n')
    jsonl_summary = profile_tool.profile_source(str(jsonl_path))
    assert jsonl_summary["format"] == "jsonl"
    assert jsonl_summary["rows"] == 2

    assert profile_tool.main(["--source", str(csv_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["name"] == "data.csv"
    assert profile_tool.main(["--source", str(tmp_path / "missing.csv")]) == 2


def test_run_sandbox_policy_and_fail_closed(tmp_path, monkeypatch, capsys):
    args = sandbox_tool.container_args(
        image="agent-sandbox:py3.11",
        project_root=tmp_path,
        deps_dir=tmp_path / "deps",
        shell_command="pytest -v",
        name="test-container",
        allow_network=False,
        user="1000:1000",
    )
    joined = " ".join(args)
    assert "rm -rf" not in sandbox_tool.CLEANUP
    assert "-delete" in sandbox_tool.CLEANUP
    assert "--network none" in joined
    assert "--cap-drop ALL" in joined
    assert "no-new-privileges:true" in joined
    assert "--read-only" in joined
    assert "--tmpfs /tmp:rw,noexec,nosuid,size=64m" in joined
    assert "--pids-limit 256" in joined
    assert "--user 1000:1000" in joined
    assert f"{tmp_path}:/ws:rw" in joined
    assert "pytest -v" in joined

    networked = sandbox_tool.container_args(
        image="img",
        project_root=tmp_path,
        deps_dir=tmp_path / "deps",
        shell_command="pip install x",
        name="install",
        allow_network=True,
        user="1000:1000",
    )
    assert "--network bridge" in " ".join(networked)

    monkeypatch.setattr(sandbox_tool.shutil, "which", lambda _name: None)
    result = sandbox_tool.run_in_sandbox(tmp_path)
    assert result["success"] is False
    assert result["unavailable"] is True
    assert sandbox_tool.main(["--project", str(tmp_path), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["unavailable"] is True


def test_run_sandbox_invokes_docker_cli(tmp_path, monkeypatch):
    project = _good_project(tmp_path / "project")
    fake_bin = tmp_path / "bin"
    log_path = tmp_path / "docker.log"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text(
        '#!/bin/sh\necho "$@" >> "$DOCKER_LOG"\nexit 0\n',
        encoding="utf-8",
    )
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("DOCKER_LOG", str(log_path))

    result = sandbox_tool.run_in_sandbox(
        project,
        "pytest -v",
        cache_dir=tmp_path / "cache",
        timeout=5,
        user="1000:1000",
        compile_gate=True,
    )
    assert result["success"] is True
    assert result["unavailable"] is False
    log = log_path.read_text(encoding="utf-8")
    assert "info" in log
    assert "image inspect" in log
    assert "--cap-drop ALL" in log
    assert "--network none" in log
    assert "compileall -q ." in log
    assert "pytest -v" in log


def test_install_skills_targets_validate_and_force(tmp_path, capsys):
    project = tmp_path / "proj"
    project.mkdir()
    assert installer.main(["--agent", "claude", "--scope", "project", "--project", str(project)]) == 0
    installed = project / ".claude" / "skills"
    assert (installed / "multi-agent-coder" / "SKILL.md").is_file()
    assert {p.name for p in installed.iterdir() if p.is_dir()} == EXPECTED_SKILLS

    assert installer.main(["--agent", "cursor", "--scope", "project", "--project", str(project)]) == 0
    assert (project / ".cursor" / "skills" / "multi-agent-coder" / "SKILL.md").is_file()

    assert installer.main(["--agent", "copilot", "--scope", "project", "--project", str(project)]) == 0
    assert (project / ".github" / "skills" / "multi-agent-coder" / "SKILL.md").is_file()

    # Existing installs require --force.
    assert installer.main(["--agent", "claude", "--scope", "project", "--project", str(project)]) == 2
    assert "Refusing to overwrite" in capsys.readouterr().err
    assert (
        installer.main(
            [
                "--agent",
                "claude",
                "--scope",
                "project",
                "--project",
                str(project),
                "--force",
                "--skill",
                "multi-agent-coder",
            ]
        )
        == 0
    )
    capsys.readouterr()
    # Dry-run does not create a new target.
    assert (
        installer.main(
            ["--agent", "generic", "--scope", "project", "--project", str(project), "--dry-run", "--json"]
        )
        == 0
    )
    assert not (project / ".agents" / "skills").exists()
    assert json.loads(capsys.readouterr().out)["dry_run"] is True

    # Symlink mode.
    link_root = tmp_path / "linked"
    assert installer.main(["--target-dir", str(link_root), "--skill", "multi-agent-coder", "--link"]) == 0
    assert (link_root / "multi-agent-coder").is_symlink()
    capsys.readouterr()

    assert installer.main(["--list", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert {item["name"] for item in listed} == EXPECTED_SKILLS


def test_install_skills_agent_paths(tmp_path, monkeypatch):
    project = tmp_path / "project"
    assert installer.target_for("claude", "project", project) == project / ".claude" / "skills"
    assert installer.target_for("cursor", "project", project) == project / ".cursor" / "skills"
    assert installer.target_for("copilot", "project", project) == project / ".github" / "skills"
    assert installer.target_for("generic", "project", project) == project / ".agents" / "skills"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    assert installer.target_for("claude", "user", project) == tmp_path / "home" / ".claude" / "skills"
    assert installer.target_for("cursor", "user", project) == tmp_path / "home" / ".cursor" / "skills"
    assert installer.target_for("copilot", "user", project) == tmp_path / "home" / ".copilot" / "skills"
    assert installer.target_for("generic", "user", project) == tmp_path / "home" / ".agents" / "skills"
