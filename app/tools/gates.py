"""Deterministic gates distilled from the vendored agent-skill checklists.

Security and "definition of done" are properties we can check exactly, so they
should not depend on a free model remembering a paragraph of instructions. Each
finding names the file and the fix, and feeds the existing repair queue.
"""

import ast
import io
import re
import tokenize
from pathlib import Path

from app.core.config import settings
from app.tools.acceptance import is_generated_test, parse_cli_spec, pick_entry_path
from app.tools.coherence import Issue, is_test_path
from app.tools.file_tools import list_files, read_file

SECRET_NAME_RE = re.compile(r"(?i)(api_?key|secret|token|password|passwd|pwd|private_?key)")
SECRET_PLACEHOLDERS = (
    "changeme",
    "change-me",
    "your_",
    "your-",
    "example",
    "dummy",
    "sample",
    "fake",
    "placeholder",
    "redacted",
    "secret",
    "xxx",
    "<",
    "${",
)
PLACEHOLDER_RE = re.compile(r"(?i)\b(TODO|FIXME|XXX)\b")
SAFE_YAML_LOADERS = {"SafeLoader", "CSafeLoader"}
SHELL_FUNCS = {"run", "call", "check_call", "check_output", "Popen"}
UNSAFE_DESERIALIZERS = {"pickle.load", "pickle.loads", "marshal.load", "marshal.loads"}
README_MIN_CHARS = 120
SECRET_MIN_CHARS = 12


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _constant(node: ast.AST) -> object:
    return node.value if isinstance(node, ast.Constant) else None


def _keyword(call: ast.Call, name: str) -> ast.AST | None:
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _loader_is_safe(value: ast.AST | None) -> bool:
    if value is None:
        return False
    name = _dotted(value).rsplit(".", 1)[-1]
    return name in SAFE_YAML_LOADERS


def _call_issues(node: ast.Call) -> list[str]:
    name = _dotted(node.func)
    short = name.rsplit(".", 1)[-1]
    problems: list[str] = []

    if name in {"eval", "exec"}:
        problems.append(f"uses {name}(), which executes arbitrary code")
    if name in {"os.system", "os.popen"}:
        problems.append(f"uses {name}(), which runs a shell command")
    if name == "asyncio.create_subprocess_shell":
        problems.append("uses create_subprocess_shell, which runs a shell command")
    if (
        name.startswith(("subprocess.", "asyncio.subprocess."))
        and short in SHELL_FUNCS
        and _constant(_keyword(node, "shell")) is True
    ):
        problems.append("runs a subprocess with shell=True, which allows command injection")
    if name in UNSAFE_DESERIALIZERS:
        problems.append(f"deserializes untrusted data with {name}()")
    if name in {"yaml.load", "yaml.unsafe_load"} and (
        name == "yaml.unsafe_load" or not _loader_is_safe(_keyword(node, "Loader"))
    ):
        problems.append("loads YAML without a safe loader (use yaml.safe_load)")
    if _constant(_keyword(node, "verify")) is False:
        problems.append("disables TLS certificate verification")
    if name == "tempfile.mktemp":
        problems.append("uses tempfile.mktemp(), which is race-prone (use mkstemp/TemporaryDirectory)")
    return problems


def _secret_issue(name: str, value: str) -> str | None:
    if len(value) < SECRET_MIN_CHARS:
        return None
    lowered = value.lower()
    if any(marker in lowered for marker in SECRET_PLACEHOLDERS):
        return None
    if name.lower().endswith(
        ("_header", "_name", "_url", "_type", "_field", "_param", "_env", "_var", "_key_name", "_path")
    ):
        return None
    if value.isupper() and "-" in value:  # header or constant name, not a secret
        return None
    return (
        f"hardcodes what looks like a secret in {name}; read it from the environment "
        "and document it in .env.example"
    )


def check_security(path: str, content: str) -> list[Issue]:
    """Static security review of one Python source file."""
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return []  # syntax is reported by the compile/coherence gates

    messages: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            messages.extend(_call_issues(node))
        targets: list[ast.AST] = []
        value: ast.AST | None = None
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        if value is None or not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            continue
        for target in targets:
            if not isinstance(target, ast.Name) or not SECRET_NAME_RE.search(target.id):
                continue
            message = _secret_issue(target.id, value.value)
            if message:
                messages.append(message)

    seen: set[str] = set()
    issues: list[Issue] = []
    for message in messages:
        if message not in seen:
            seen.add(message)
            issues.append(Issue(path, message))
    return issues


def _comment_markers(content: str) -> list[str]:
    markers: list[str] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(content).readline)
        for token in tokens:
            if token.type == tokenize.COMMENT:
                match = PLACEHOLDER_RE.search(token.string)
                if match:
                    markers.append(match.group(1).upper())
    except (tokenize.TokenError, IndentationError):
        return []
    return markers


def _is_main_guard(test: ast.AST) -> bool:
    names = {node.id for node in ast.walk(test) if isinstance(node, ast.Name)}
    constants = {node.value for node in ast.walk(test) if isinstance(node, ast.Constant)}
    return "__name__" in names and "__main__" in constants


def _has_entry_point(project_name: str, files: list[str], source_files: list[str]) -> bool:
    if pick_entry_path(files):
        return True
    for path in source_files:
        try:
            tree = ast.parse(read_file(project_name, path))
        except (SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.If) and _is_main_guard(node.test):
                return True
            if isinstance(node, ast.Assign | ast.AnnAssign) and isinstance(node.value, ast.Call):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                framework = _dotted(node.value.func).lower()
                if any(fw in framework for fw in ("fastapi", "flask", "typer", "click")) and any(
                    isinstance(t, ast.Name) and t.id in {"app", "application", "cli"} for t in targets
                ):
                    return True
    return False


def _first_test_target(manifest_paths: set[str]) -> str:
    for path in sorted(manifest_paths):
        if is_test_path(path) and not is_generated_test(path):
            return path
    return "tests/test_main.py"


def check_definition_of_done(
    project_name: str,
    task: str,
    manifest: list[dict] | None = None,
) -> list[Issue]:
    """Check the standing checklist: tests, docs, entry point, no placeholders."""
    files = list_files(project_name)
    manifest_paths = {str(item.get("path", "")) for item in (manifest or [])}
    manifest_names = {Path(path).name for path in manifest_paths}
    task_text = (task or "").lower()
    source_files = [p for p in files if p.endswith(".py") and not is_test_path(p)]
    issues: list[Issue] = []

    wants_tests = "test" in task_text or any(is_test_path(p) for p in manifest_paths)
    model_tests = [p for p in files if is_test_path(p) and not is_generated_test(p)]
    if wants_tests and not model_tests:
        issues.append(
            Issue(
                _first_test_target(manifest_paths),
                "no project test file exists; add pytest tests that prove the documented behavior",
            )
        )

    wants_readme = "readme" in task_text or "README.md" in manifest_paths
    readme = read_file(project_name, "README.md") if "README.md" in files else None
    if wants_readme:
        if readme is None:
            issues.append(Issue("README.md", "README.md is missing; document install, usage and commands"))
        elif len(readme.strip()) < README_MIN_CHARS:
            issues.append(
                Issue("README.md", "README.md is too thin to document usage; add commands and examples")
            )
        else:
            spec = parse_cli_spec(task, files)
            if spec is not None:
                lowered = readme.lower()
                missing = [
                    command.name
                    for command in spec.commands
                    if not re.search(rf"\b{re.escape(command.name.lower())}\b", lowered)
                ]
                if missing:
                    issues.append(
                        Issue(
                            "README.md",
                            f"README does not document command(s): {', '.join(missing)}",
                        )
                    )

    wants_docker = "dockerfile" in task_text or "docker" in task_text or "Dockerfile" in manifest_names
    if wants_docker and "Dockerfile" not in {Path(p).name for p in files}:
        issues.append(Issue("Dockerfile", "Dockerfile is missing; add a runnable, non-root image"))

    deps = [name for name in ("requirements.txt", "pyproject.toml") if name in manifest_names]
    if deps and not any(name in {Path(p).name for p in files} for name in deps):
        issues.append(Issue(deps[0], f"{deps[0]} is missing; declare the runtime dependencies"))

    for path in files:
        if not path.endswith(".py"):
            continue
        markers = _comment_markers(read_file(project_name, path))
        if markers:
            issues.append(
                Issue(path, f"contains a {markers[0]} marker; finish the implementation before shipping")
            )

    wants_entry = bool(
        re.search(
            r"\b(cli|command-line|command line|entry point|main\.py|api|rest|fastapi|flask|service|endpoint)\b",
            task_text,
        )
    ) or any(path in {"src/main.py", "main.py", "app/main.py"} for path in manifest_paths)
    if wants_entry and not _has_entry_point(project_name, files, source_files):
        target = next(
            (
                path
                for path in sorted(manifest_paths)
                if path.endswith(".py") and ("main" in path or "cli" in path)
            ),
            "src/main.py",
        )
        issues.append(
            Issue(
                target,
                "no runnable entry point found (module with a __main__ block or a FastAPI/Flask app)",
            )
        )
    return issues


def check_project_gates(
    project_name: str,
    task: str,
    manifest: list[dict] | None = None,
) -> list[Issue]:
    """Security across source files + the definition of done, deduplicated."""
    if not settings.static_gates:
        return []
    issues: list[Issue] = []
    for path in list_files(project_name):
        if path.endswith(".py") and not is_test_path(path):
            issues.extend(check_security(path, read_file(project_name, path)))
    issues.extend(check_definition_of_done(project_name, task, manifest))
    seen: set[tuple[str, str]] = set()
    unique: list[Issue] = []
    for issue in issues:
        key = (issue.test_file, issue.message)
        if key not in seen:
            seen.add(key)
            unique.append(issue)
    return unique


def build_gate_queue(issues: list[Issue], limit: int = 3) -> list[dict]:
    """One repair entry per offending file, carrying the exact findings."""
    by_path: dict[str, list[str]] = {}
    for issue in issues:
        messages = by_path.setdefault(issue.test_file, [])
        if issue.message not in messages:
            messages.append(issue.message)
    return [
        {
            "path": path,
            "purpose": ("Satisfy the quality gate: " + "; ".join(messages[:limit]))[:500],
        }
        for path, messages in by_path.items()
    ]
