#!/usr/bin/env python3
"""Preflight/final validation: syntax, coherence, gates, repair and sandbox."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ACC = "tests/test_acceptance_spec.py"
IGNORED = {"__pycache__", ".sandbox-cache", ".pytest_cache", ".ruff_cache", ".git", ".mypy_cache", ".venv", "node_modules"}  # fmt: skip
ENTRIES = ("src/main.py", "main.py", "src/cli.py", "cli.py", "src/__main__.py", "app/main.py")
CLI = ("command-line", "command line", "cli", "argparse", "console script")
SECRET_RE = re.compile(r"(?i)(api_?key|secret|token|password|passwd|pwd|private_?key)")
SAFE_SECRET = re.compile(
    r"changeme|change-me|your[_-]|example|dummy|sample|fake|placeholder|redacted|secret|xxx|<|\$\{", re.I
)
UNSAFE = {"ev" + "al", "ex" + "ec", "pickle.load", "pickle.loads", "marshal.load", "marshal.loads", "tempfile.mktemp"}  # fmt: skip


def project_root(project):
    root = Path(project).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Missing dir: {root}")
    return root


def safe_path(root, relative_path):
    target = (root / relative_path).resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"Bad path: {relative_path}")
    return target


def list_files(project):
    root = project_root(project)
    return sorted(
        rel.as_posix()
        for p in root.rglob("*")
        if p.is_file()
        for rel in [p.relative_to(root)]
        if not any(part in IGNORED for part in rel.parts)
    )


def read_file(project, relative_path):
    path = safe_path(project_root(project), relative_path)
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def load_manifest(path):
    if not path:
        return []
    data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    data = data.get("file_manifest", []) if isinstance(data, dict) else data
    if not isinstance(data, list):
        return []
    return [
        {"path": p.strip(), "purpose": str(x.get("purpose", "")) if isinstance(x, dict) else ""}
        for x in data
        for p in [x.get("path", "") if isinstance(x, dict) else x]
        if isinstance(p, str) and p.strip()
    ]


def is_test(path):
    name = path.rsplit("/", 1)[-1].lower()
    return (
        (path.startswith("tests/") and name.endswith(".py"))
        or name.startswith("test_")
        or name.endswith("_test.py")
    )


def is_generated(path):
    return path.replace("\\", "/").endswith(ACC)


def pick_entry(files):
    return next((x for x in ENTRIES if x in files), None)


class Issue:
    def __init__(self, file, message, related=()):
        self.test_file, self.message, self.related = file, message, related

    def to_dict(self):
        return {"file": self.test_file, "message": self.message, "related": list(self.related)}


def check_syntax(project):
    root = project_root(project)
    out = []
    for path in list_files(root):
        if path.endswith(".py"):
            try:
                ast.parse(read_file(root, path))
            except SyntaxError as exc:
                out.append(Issue(path, f"syntax error at line {exc.lineno}: {exc.msg}"))
    return out


def _commands(task, files):
    text = (task or "").lower()
    if not any(m in text for m in CLI) or pick_entry(files) is None:
        return []
    match = re.search(r"(?is)\bcommands?\s*:\s*(.+?)(?:\.\s|\.$|$)", task)
    if not match:
        return []
    out = []
    for seg in re.split(r",(?![^<]*>)", match.group(1)):
        tok = seg.split()
        if tok:
            name = re.sub(r"[^a-z0-9_-]", "", tok[0].lower())
            if name:
                out.append((name, re.findall(r"<([A-Za-z_][A-Za-z0-9_]*)>", seg)))
    return out if len(out) >= 2 else []


def _generate_acceptance(root, task, timeout):
    files = list_files(root)
    cmds, entry = _commands(task, files), pick_entry(files)
    if not cmds or entry is None:
        return {"generated": False}
    module = entry[:-3].replace("/", ".").removesuffix(".__main__")
    names = [c[0] for c in cmds]
    body = f"@pytest.mark.parametrize('n', {names!r})\ndef test_cli(n, tmp_path):\n    r = run('--help', cwd=tmp_path)\n    assert r.returncode == 0, r.stderr\n    assert n in (r.stdout + r.stderr).lower()\n"
    text = f'''"""Acceptance tests; do not edit."""
import os, subprocess, sys
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[1]
ENTRY = {module!r}
def run(*a, cwd):
    env = {{**os.environ, "PYTHONPATH": str(ROOT)}}
    return subprocess.run([sys.executable, "-m", ENTRY, *a], cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout={timeout})
{body}'''
    path = safe_path(root, ACC)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return {
        "generated": True,
        "test_path": ACC,
        "written": str(path),
        "entry_module": module,
        "read_only": True,
    }


def _names(tree):
    names = set()
    for n in tree.body:
        if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(n.name)
        elif isinstance(n, ast.Assign):
            names.update(t.id for t in n.targets if isinstance(t, ast.Name))
        elif isinstance(n, ast.Import | ast.ImportFrom):
            names.update((a.asname or a.name).split(".")[0] for a in n.names if a.name != "*")
    return names


def check_coherence(project):
    root = project_root(project)
    mods = {}
    for p in list_files(root):
        if p.endswith(".py") and not is_test(p):
            try:
                mods[p[:-3].replace("/", ".").removesuffix(".__init__")] = (
                    p,
                    _names(ast.parse(read_file(root, p))),
                )
            except SyntaxError:
                pass
    out, seen = [], set()

    def add(p, m, r=()):
        if (p, m) not in seen:
            seen.add((p, m))
            out.append(Issue(p, m, r))

    for tp in list_files(root):
        if not tp.endswith(".py") or not is_test(tp):
            continue
        try:
            tree = ast.parse(read_file(root, tp))
        except SyntaxError as exc:
            add(tp, f"syntax error at line {exc.lineno}: {exc.msg}")
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module:
                mod = mods.get(n.module)
                if mod is None:
                    if n.module.split(".")[0] in ("src", "app"):
                        add(tp, f"missing module {n.module}")
                    continue
                for a in n.names:
                    if a.name != "*" and a.name not in mod[1]:
                        add(tp, f"missing name {a.name} in {n.module}", (mod[0],))
        if not is_generated(tp):
            tests = [
                n
                for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name.startswith("test_")
            ]
            asserts = [n for n in ast.walk(tree) if isinstance(n, ast.Assert)]
            raises = any(isinstance(n, ast.Attribute) and n.attr == "raises" for n in ast.walk(tree))
            if not tests:
                add(tp, "no test_* functions")
            elif not asserts and not raises:
                add(tp, "no assertions")
            elif asserts and all(isinstance(a.test, ast.Constant) for a in asserts):
                add(tp, "constant assertions")
    return out


def _queue(issues, prefix, limit=3):
    by_path = {}
    for issue in issues:
        msgs = by_path.setdefault(issue.test_file, [])
        if issue.message not in msgs:
            msgs.append(issue.message)
    return [{"path": p, "purpose": (prefix + "; ".join(m[:limit]))[:500]} for p, m in by_path.items()]


def check_security(path, content):
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return []
    bad = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            name = ast.unparse(n.func)
            kw = {k.arg: k.value for k in n.keywords if k.arg}
            shell, loader, verify = kw.get("shell"), kw.get("Loader"), kw.get("verify")
            os_call = name.startswith("os.") and name[3:] in {"system", "popen"}
            async_shell = name.startswith("asyncio.create_subprocess_") and not name.endswith("ex" + "ec")
            if (
                name in UNSAFE
                or os_call
                or async_shell
                or (
                    name.startswith(("subprocess.", "asyncio.subprocess."))
                    and isinstance(shell, ast.Constant)
                    and shell.value is True
                )
            ):
                bad.append(f"unsafe call {name}()")
            if name in {"yaml.load", "yaml.unsafe_load"} and not (
                loader is not None and ast.unparse(loader).endswith(("SafeLoader", "CSafeLoader"))
            ):
                bad.append("unsafe YAML")
            if isinstance(verify, ast.Constant) and verify.value is False:
                bad.append("TLS disabled")
        elif isinstance(n, ast.Assign | ast.AnnAssign):
            val, targets = n.value, n.targets if isinstance(n, ast.Assign) else [n.target]
            if (
                isinstance(val, ast.Constant)
                and isinstance(val.value, str)
                and len(val.value) >= 12
                and not SAFE_SECRET.search(val.value)
            ):
                bad += [
                    f"secret-like value in {t.id}"
                    for t in targets
                    if isinstance(t, ast.Name) and SECRET_RE.search(t.id)
                ]
    return [Issue(path, m) for m in dict.fromkeys(bad)]


def check_gates(project, task, manifest):
    root = project_root(project)
    files = list_files(root)
    names = {Path(p).name for p in files}
    out = [
        i
        for p in files
        if p.endswith(".py") and not is_test(p)
        for i in check_security(p, read_file(root, p))
    ]
    seen = {(i.test_file, i.message) for i in out}

    def add(p, m, r=()):
        if (p, m) not in seen:
            seen.add((p, m))
            out.append(Issue(p, m, r))

    mp = {str(x.get("path", "")) for x in manifest or []}
    mn = {Path(p).name for p in mp}
    text = (task or "").lower()
    if ("test" in text or any(is_test(p) for p in mp)) and not any(
        is_test(p) and not is_generated(p) for p in files
    ):
        add("tests/test_main.py", "missing test file")
    if "readme" in text or "README.md" in mp:
        readme = read_file(root, "README.md") if "README.md" in files else None
        if readme is None or len(readme.strip()) < 120:
            add("README.md", "README missing or too thin")
        else:
            miss = [n for n, _ in _commands(task, files) if n not in readme.lower()]
            if miss:
                add("README.md", f"README omits: {', '.join(miss)}")
    if ("dockerfile" in text or "docker" in text or "Dockerfile" in mn) and "Dockerfile" not in names:
        add("Dockerfile", "missing Dockerfile")
    deps = [n for n in ("requirements.txt", "pyproject.toml") if n in mn]
    if deps and not any(n in names for n in deps):
        add(deps[0], f"missing {deps[0]}")
    sources = [read_file(root, p) for p in files if p.endswith(".py") and not is_test(p)]
    wants = bool(
        re.search(r"\b(cli|api|fastapi|flask|service|endpoint|entry point|main\.py)\b", text)
    ) or any(p in {"src/main.py", "main.py", "app/main.py"} for p in mp)
    if (
        wants
        and not pick_entry(files)
        and not any("__main__" in c or re.search(r"FastAPI|Flask|Typer|click", c) for c in sources)
    ):
        add("src/main.py", "no entry point")
    return out


def merge_repair_queues(*queues):
    merged, order = {}, []
    for q in queues:
        for it in q:
            p = it["path"]
            if p not in merged:
                merged[p] = {"path": p, "purpose": it.get("purpose", "")}
                order.append(p)
            elif it.get("purpose") and it["purpose"] not in merged[p]["purpose"]:
                merged[p]["purpose"] = (merged[p]["purpose"] + "; " + it["purpose"])[:500]
    return [merged[p] for p in order]


def build_fix_queue(project, logs):
    root, raw = project_root(project), logs or ""
    low, files = raw.lower(), list_files(root)
    entry, q = pick_entry(files), []
    if "requirements.txt" in files and re.search(
        r"no matching distribution|could not find a version|invalid requirement", low
    ):
        return [{"path": "requirements.txt", "purpose": "Fix deps install"}]
    missing = re.findall(r"no module named '([^']+)'", low)
    if (
        "requirements.txt" in files
        and "modulenotfounderror" in low
        and any(m.split(".")[0] not in ("src", "tests") for m in missing)
    ):
        q.append({"path": "requirements.txt", "purpose": "Add missing dependency"})
    cands = [
        *(p.replace("\\", "/").split("/ws/", 1)[-1] for p in re.findall(r'File "([^"]+\.py)"', raw)),
        *(m.replace(".", "/") + ".py" for m in missing),
    ]
    for p in dict.fromkeys(cands):
        if p in files and not is_test(p):
            q.append({"path": p, "purpose": "Fix import/traceback here"})
    for t in [f for f in files if is_test(f) and not is_generated(f)][:1]:
        q.append({"path": t, "purpose": "Fix test imports, fixtures and assertions"})
    if "test_acceptance_spec" in raw and entry:
        q.append({"path": entry, "purpose": "Fix CLI acceptance behavior"})
    q.append({"path": entry or "src/main.py", "purpose": "Fix app code for failing tests"})
    return merge_repair_queues(q)


def run_in_sandbox(
    project,
    command="pytest -v",
    *,
    timeout=300,
    image="agent-sandbox:py3.11",
    cache_dir=".sandbox-cache",
    compile_gate=False,
    **_kw,
):
    root = project_root(project)
    cmd = f"python -m compileall -q . && {command}" if compile_gate else command
    try:
        ok = (
            shutil.which("docker")
            and subprocess.run(["docker", "info"], capture_output=True, timeout=10, check=False).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        return {"exit_code": -1, "success": False, "unavailable": True, "logs": "Docker unavailable"}
    img = (
        image
        if subprocess.run(["docker", "image", "inspect", image], capture_output=True, check=False).returncode
        == 0
        else "python:3.11-slim"
    )
    deps = Path(cache_dir).expanduser().resolve() / root.name / "deps"
    deps.mkdir(parents=True, exist_ok=True)

    def run(net, shell, secs):
        q = shlex.quote
        line = f"docker run --rm --cap-drop ALL --security-opt no-new-privileges:true --pids-limit 256 --memory 1g --memory-swap 1g --cpus 1.0 --read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m --network {net} --user {os.getuid()}:{os.getgid()} -v {q(str(root))}:/ws:rw -v {q(str(deps))}:/deps:rw -w /ws -e HOME=/tmp -e PYTHONPATH=/deps -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPYCACHEPREFIX=/tmp/pycache {img} sh -c {q(shell)}"
        try:
            p = subprocess.run(shlex.split(line), capture_output=True, text=True, timeout=secs, check=False)
            return p.returncode, (p.stdout or "") + (p.stderr or "")
        except subprocess.TimeoutExpired:
            return -1, f"timed out after {secs}s"

    inst = ""
    if "requirements.txt" in list_files(root):
        c = "pip install -q --disable-pip-version-check --no-cache-dir --target /deps -r /ws/requirements.txt"
        if img != image:
            c += " && pip install -q --disable-pip-version-check --no-cache-dir --target /deps pytest"
        inst = run("bridge", c, timeout)[1]
    clean = "find . -name '*.py[co]' -delete 2>/dev/null; find . -depth -type d -name __pycache__ -delete 2>/dev/null; find .pytest_cache -delete 2>/dev/null; find . -maxdepth 1 -type f \\( -name '.coverage' -o -name '*.db' -o -name '*.sqlite*' \\) -delete 2>/dev/null"
    code, logs = run("none", f"{cmd}; __s=$?; {clean}; exit $__s", timeout)
    return {
        "exit_code": code,
        "success": code == 0,
        "unavailable": False,
        "logs": f"{inst}\n{logs}".strip()[-20000:],
    }


def validate_project(
    project,
    task,
    *,
    manifest=None,
    generate_acceptance=False,
    acceptance_timeout=30,
    run_tests=False,
    test_command="pytest -v",
    sandbox_timeout=300,
    sandbox_image="agent-sandbox:py3.11",
    cache_dir=".sandbox-cache",
    static_only=False,
):
    root = project_root(project)
    acc = (
        _generate_acceptance(root, task, acceptance_timeout) if generate_acceptance else {"generated": False}
    )
    syn = check_syntax(root)
    coh = [] if static_only else check_coherence(root)
    gat = [] if static_only else check_gates(root, task, manifest)
    issues = [*syn, *coh, *gat]
    q = merge_repair_queues(
        _queue(syn, "Fix syntax error: ", 2),
        _queue(coh, "Fix test vs source API: "),
        _queue(gat, "Fix quality gate: "),
    )
    tests, passed, unavailable = None, not issues, False
    if run_tests and not issues:
        tests = run_in_sandbox(
            root,
            test_command,
            timeout=sandbox_timeout,
            image=sandbox_image,
            cache_dir=cache_dir,
            compile_gate=True,
        )
        passed, unavailable = bool(tests.get("success")), bool(tests.get("unavailable"))
        if not passed and not unavailable:
            q = merge_repair_queues(q, build_fix_queue(root, tests.get("logs", "")))
    return {
        "passed": passed and not unavailable,
        "unavailable": unavailable,
        "syntax_issues": [i.to_dict() for i in syn],
        "coherence_issues": [i.to_dict() for i in coh],
        "gate_issues": [i.to_dict() for i in gat],
        "issues": [i.to_dict() for i in issues],
        "repair_queue": q,
        "acceptance": acc,
        "tests": tests,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project", required=True)
    p.add_argument("--task", required=True)
    p.add_argument("--manifest")
    p.add_argument("--generate-acceptance", action="store_true")
    p.add_argument("--acceptance-timeout", type=int, default=30)
    p.add_argument("--run-tests", action="store_true")
    p.add_argument("--test-command", default="pytest -v")
    p.add_argument("--sandbox-timeout", type=int, default=300)
    p.add_argument("--image", default="agent-sandbox:py3.11")
    p.add_argument("--cache-dir", default=".sandbox-cache")
    p.add_argument("--static-only", action="store_true")
    p.add_argument("--json", action="store_true", dest="as_json")
    a = p.parse_args(argv)
    opts = {k: v for k, v in vars(a).items() if k not in {"project", "task", "manifest", "as_json"}}
    opts["sandbox_image"] = opts.pop("image")
    try:
        r = validate_project(a.project, a.task, manifest=load_manifest(a.manifest), **opts)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if a.as_json:
        print(json.dumps(r, indent=2))
    else:
        print("Delivery validation:", "PASS" if r["passed"] else "FAIL")
        for i in r["issues"][:30]:
            print(f"- {i['file']}: {i['message']}")
        if r["tests"] is not None:
            print("Sandbox tests:", "PASS" if r["tests"]["success"] else "FAIL")
        for i in r["repair_queue"]:
            print(f"- {i['path']}: {i['purpose']}")
    return 0 if r["passed"] else (2 if r["unavailable"] else 1)


if __name__ == "__main__":
    raise SystemExit(main())
