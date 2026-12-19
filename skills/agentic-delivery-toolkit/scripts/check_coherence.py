#!/usr/bin/env python3
"""Deterministic coherence checks between tests and source modules.

Ported from ``multi_agent_coder``'s ``app/tools/coherence.py`` so tests can be
checked before running pytest. It catches invented names, wrong signatures,
missing modules, bad mock targets, undefined globals and test files that prove
nothing - all from the real AST, without a model call.
"""

from __future__ import annotations

import argparse
import ast
import builtins
import difflib
import json
import symtable
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _project import list_files, project_root, read_file  # noqa: E402
from generate_acceptance import is_generated_test  # noqa: E402

SOURCE_ROOTS = ("src", "app")
MAX_SUMMARY_CHARS = 1400

IMPLICIT_GLOBALS = {
    "__name__",
    "__file__",
    "__doc__",
    "__package__",
    "__spec__",
    "__loader__",
    "__builtins__",
    "__annotations__",
}
KNOWN_GLOBALS = frozenset(dir(builtins)) | IMPLICIT_GLOBALS


@dataclass(frozen=True)
class Signature:
    positional: tuple[str, ...] = ()
    required: int = 0
    keywords: frozenset[str] = frozenset()
    required_keywords: frozenset[str] = frozenset()
    varargs: bool = False
    varkw: bool = False


@dataclass
class Module:
    name: str
    path: str
    names: set[str] = field(default_factory=set)
    functions: dict[str, Signature] = field(default_factory=dict)
    classes: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Issue:
    test_file: str
    message: str
    related: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        data = asdict(self)
        data["file"] = data.pop("test_file")
        data["related"] = list(self.related)
        return data


def is_test_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    return (
        (path.startswith("tests/") and name.endswith(".py"))
        or name.startswith("test_")
        or name.endswith("_test.py")
    )


def module_name(path: str) -> str:
    """``src/main.py`` -> ``src.main``; ``src/__init__.py`` -> ``src``."""
    parts = path.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> Signature:
    args = node.args
    positional = tuple(a.arg for a in [*args.posonlyargs, *args.args])
    required = len(positional) - len(args.defaults)
    required_kw = frozenset(
        a.arg for a, default in zip(args.kwonlyargs, args.kw_defaults, strict=True) if default is None
    )
    return Signature(
        positional=positional,
        required=required,
        keywords=frozenset(a.arg for a in args.kwonlyargs),
        required_keywords=required_kw,
        varargs=args.vararg is not None,
        varkw=args.kwarg is not None,
    )


def _collect_module(name: str, path: str, tree: ast.Module) -> Module:
    mod = Module(name=name, path=path)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            mod.names.add(node.name)
            mod.functions[node.name] = _signature(node)
        elif isinstance(node, ast.ClassDef):
            mod.names.add(node.name)
            mod.classes[node.name] = [
                child.name
                for child in node.body
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef)
                and not child.name.startswith("_")
            ]
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    mod.names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            mod.names.add(node.target.id)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                mod.names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    mod.names.add(alias.asname or alias.name)
        elif isinstance(node, ast.TypeAlias):
            if isinstance(node.name, ast.Name):
                mod.names.add(node.name.id)
    return mod


def scan_project(project: str | Path) -> dict[str, Module]:
    """Index every non-test Python module in the project. Unparseable files are skipped."""
    root = project_root(project)
    modules: dict[str, Module] = {}
    for path in list_files(root):
        if not path.endswith(".py") or is_test_path(path):
            continue
        try:
            tree = ast.parse(read_file(root, path))
        except (SyntaxError, ValueError):
            continue
        name = module_name(path)
        modules[name] = _collect_module(name, path, tree)
    return modules


def _short(names: set[str], limit: int = 8) -> str:
    ordered = sorted(n for n in names if not n.startswith("_"))
    shown = ", ".join(ordered[:limit])
    return shown + (", ..." if len(ordered) > limit else "")


def _suggest(name: str, candidates: set[str]) -> str:
    close = difflib.get_close_matches(name, sorted(candidates), n=1, cutoff=0.6)
    return f" (did you mean {close[0]!r}?)" if close else ""


def api_summary(project: str | Path) -> str:
    """Compact public API listing used in coder/reviewer prompts."""
    root = project_root(project)
    lines: list[str] = []
    for mod in scan_project(root).values():
        if mod.name.split(".")[0] not in SOURCE_ROOTS:
            continue
        parts: list[str] = []
        constants = sorted(n for n in mod.names if n.isupper())
        if constants:
            parts.append("constants: " + ", ".join(constants[:6]))
        for fn, sig in mod.functions.items():
            if fn.startswith("_"):
                continue
            params = ", ".join(sig.positional)
            if sig.varargs:
                params += ", *args"
            if sig.varkw:
                params += ", **kwargs"
            parts.append(f"def {fn}({params})")
        for cls, methods in mod.classes.items():
            if cls.startswith("_"):
                continue
            parts.append(f"class {cls} [{', '.join(methods[:6])}]")
        if parts:
            lines.append(f"{mod.path}: " + "; ".join(parts))
    text = "\n".join(lines)
    return text[:MAX_SUMMARY_CHARS]


def _module_bindings(tree: ast.AST, modules: dict[str, Module]) -> dict[str, Module]:
    bound: dict[str, Module] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in modules:
                    bound[alias.asname or alias.name] = modules[alias.name]
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                full = f"{node.module}.{alias.name}"
                if full in modules:
                    bound[alias.asname or alias.name] = modules[full]
    return bound


def _check_call(call: ast.Call, sig: Signature, label: str) -> str | None:
    if any(isinstance(a, ast.Starred) for a in call.args):
        return None
    if any(k.arg is None for k in call.keywords):
        return None
    positional = len(call.args)
    kwargs = {k.arg for k in call.keywords if k.arg}
    if not sig.varargs and positional > len(sig.positional):
        return (
            f"calls {label} with {positional} positional args, "
            f"but it accepts {len(sig.positional)} ({', '.join(sig.positional)})"
        )
    if not sig.varkw:
        unknown = kwargs - sig.keywords - set(sig.positional)
        if unknown:
            return f"calls {label} with unknown keyword(s) {sorted(unknown)}"
    covered = positional + len(kwargs & set(sig.positional))
    if covered < sig.required and not sig.varargs:
        return f"calls {label} with too few arguments (needs {sig.required})"
    if not sig.required_keywords.issubset(kwargs):
        missing = sorted(sig.required_keywords - kwargs)
        return f"calls {label} without required keyword(s) {missing}"
    return None


def _check_imports(
    tree: ast.AST,
    modules: dict[str, Module],
    test_path: str,
    bound: dict[str, Module],
    strict: bool,
) -> list[Issue]:
    issues: list[Issue] = []
    imports: dict[str, tuple[Module, str]] = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            mod = modules.get(node.module)
            if mod is None:
                submodules = [f"{node.module}.{a.name}" in modules for a in node.names if a.name != "*"]
                if submodules and all(submodules):
                    continue
                if strict and node.module.split(".")[0] in SOURCE_ROOTS:
                    issues.append(Issue(test_path, f"imports from missing module {node.module!r}", ()))
                continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                if alias.name not in mod.names:
                    issues.append(
                        Issue(
                            test_path,
                            f"imports {alias.name!r} from {node.module!r}, which does not define it "
                            f"(available: {_short(mod.names)}){_suggest(alias.name, mod.names)}",
                            (mod.path,),
                        )
                    )
                else:
                    imports[alias.asname or alias.name] = (mod, alias.name)

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            mod = bound.get(node.value.id)
            if mod is not None and node.attr not in mod.names:
                issues.append(
                    Issue(
                        test_path,
                        f"accesses {node.value.id}.{node.attr}, but {mod.name!r} does not define it "
                        f"(available: {_short(mod.names)}){_suggest(node.attr, mod.names)}",
                        (mod.path,),
                    )
                )
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in imports:
                mod, name = imports[func.id]
                sig = mod.functions.get(name)
                if sig is not None:
                    problem = _check_call(node, sig, name)
                    if problem:
                        issues.append(Issue(test_path, problem, (mod.path,)))
            elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                mod = bound.get(func.value.id)
                if mod is not None:
                    sig = mod.functions.get(func.attr)
                    if sig is not None:
                        problem = _check_call(node, sig, f"{func.value.id}.{func.attr}")
                        if problem:
                            issues.append(Issue(test_path, problem, (mod.path,)))
    return issues


def _check_patch_targets(
    tree: ast.AST, modules: dict[str, Module], test_path: str, bound: dict[str, Module]
) -> list[Issue]:
    issues: list[Issue] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        targets: list[tuple[Module, str, str]] = []
        if name in {"patch", "setattr"}:
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    module_part, _, attr = arg.value.rpartition(".")
                    if module_part in modules and attr:
                        targets.append((modules[module_part], attr, arg.value))
        elif name == "object" and len(node.args) >= 2:
            first, second = node.args[0], node.args[1]
            if (
                isinstance(first, ast.Name)
                and first.id in bound
                and isinstance(second, ast.Constant)
                and isinstance(second.value, str)
            ):
                targets.append((bound[first.id], second.value, second.value))
        for mod, attr, label in targets:
            if attr in mod.names:
                continue
            issues.append(
                Issue(
                    test_path,
                    f"patches {label!r}, but {mod.name!r} does not define {attr!r} "
                    f"(available: {_short(mod.names)}){_suggest(attr, mod.names)}",
                    (mod.path,),
                )
            )
    return issues


def _undefined_globals(source: str, filename: str) -> list[str]:
    try:
        top = symtable.symtable(source, filename, "exec")
    except SyntaxError:
        return []
    defined = {
        sym.get_name()
        for sym in top.get_symbols()
        if sym.is_assigned() or sym.is_imported() or sym.is_parameter() or sym.is_namespace()
    }
    missing: list[str] = []
    tables = [top]
    while tables:
        table = tables.pop()
        tables.extend(table.get_children())
        for sym in table.get_symbols():
            name = sym.get_name()
            if (
                sym.is_referenced()
                and sym.is_global()
                and name not in defined
                and name not in KNOWN_GLOBALS
                and name not in missing
            ):
                missing.append(name)
    return missing


def _check_test_design(tree: ast.AST, modules: dict[str, Module], test_path: str) -> list[Issue]:
    issues: list[Issue] = []
    tests = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test_")
    ]
    if not tests:
        return [Issue(test_path, "defines no test_* functions")]

    asserts = [node for node in ast.walk(tree) if isinstance(node, ast.Assert)]
    uses_raises = any(isinstance(node, ast.Attribute) and node.attr == "raises" for node in ast.walk(tree))
    if not asserts and not uses_raises:
        issues.append(Issue(test_path, "contains no assertions (no assert, no pytest.raises)"))
    elif asserts and all(isinstance(assertion.test, ast.Constant) for assertion in asserts):
        issues.append(Issue(test_path, "every assertion is a constant (assert True)"))

    for test in tests:
        body_asserts = any(isinstance(node, ast.Assert) for node in ast.walk(test))
        body_raises = any(
            isinstance(node, ast.Attribute) and node.attr == "raises" for node in ast.walk(test)
        )
        if not body_asserts and not body_raises:
            issues.append(Issue(test_path, f"{test.name} has no assertions"))

    imports_source = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports_source |= any(
                alias.name.split(".")[0] in SOURCE_ROOTS or alias.name in modules for alias in node.names
            )
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in SOURCE_ROOTS or node.module in modules:
                imports_source = True
            else:
                imports_source |= any(f"{node.module}.{a.name}" in modules for a in node.names)
    imports_subprocess = any(
        (isinstance(node, ast.Import) and any(a.name == "subprocess" for a in node.names))
        or (isinstance(node, ast.ImportFrom) and node.module == "subprocess")
        for node in ast.walk(tree)
    )
    if modules and not imports_source and not imports_subprocess:
        issues.append(Issue(test_path, "does not import project code, so it cannot test the source"))
    return issues


def check_test_source(
    test_path: str, content: str, modules: dict[str, Module], strict: bool = True
) -> list[Issue]:
    """Check one test file against the indexed modules. Pure and side-effect free."""
    try:
        tree = ast.parse(content)
    except SyntaxError as e:
        return [Issue(test_path, f"syntax error at line {e.lineno}: {e.msg}")]
    bound = _module_bindings(tree, modules)
    found = [
        *_check_imports(tree, modules, test_path, bound, strict),
        *_check_patch_targets(tree, modules, test_path, bound),
    ]
    missing = _undefined_globals(content, test_path)
    if missing:
        found.append(
            Issue(
                test_path,
                f"uses undefined name(s) {missing[:3]} without importing or defining them",
            )
        )
    if not is_generated_test(test_path):
        found.extend(_check_test_design(tree, modules, test_path))
    seen: set[str] = set()
    issues: list[Issue] = []
    for issue in found:
        if issue.message not in seen:
            seen.add(issue.message)
            issues.append(issue)
    return issues


def check_test_file(project: str | Path, test_path: str, content: str | None = None) -> list[Issue]:
    """Reviewer gate: lenient about modules that may still be scaffolded."""
    root = project_root(project)
    modules = scan_project(root)
    if content is None:
        content = read_file(root, test_path)
    return check_test_source(test_path, content, modules, strict=False)


def undefined_names(path: str, content: str) -> list[str]:
    return _undefined_globals(content, path)


def check_source_file(path: str, content: str) -> list[Issue]:
    try:
        ast.parse(content)
    except SyntaxError as e:
        return [Issue(path, f"syntax error at line {e.lineno}: {e.msg}")]
    missing = _undefined_globals(content, path)
    if not missing:
        return []
    return [
        Issue(
            path,
            f"uses undefined name(s) {missing[:3]} without importing or defining them",
        )
    ]


def check_project(project: str | Path) -> list[Issue]:
    """Check every test file on disk, deduplicating identical messages."""
    root = project_root(project)
    modules = scan_project(root)
    issues: list[Issue] = []
    seen: set[tuple[str, str]] = set()
    for path in list_files(root):
        if not path.endswith(".py") or not is_test_path(path):
            continue
        for issue in check_test_source(path, read_file(root, path), modules):
            key = (issue.test_file, issue.message)
            if key not in seen:
                seen.add(key)
                issues.append(issue)
    return issues


def format_issues(issues: list[Issue], limit: int = 8) -> str:
    return "\n".join(f"- {issue.test_file}: {issue.message}" for issue in issues[:limit])


def build_coherence_queue(issues: list[Issue]) -> list[dict]:
    """One repair entry per test file, carrying the exact contradictions."""
    by_file: dict[str, list[str]] = {}
    for issue in issues:
        messages = by_file.setdefault(issue.test_file, [])
        if issue.message not in messages:
            messages.append(issue.message)
    queue: list[dict] = []
    for path, messages in by_file.items():
        purpose = "Fix the test to match the real source API: " + "; ".join(messages[:3])
        queue.append({"path": path, "purpose": purpose[:500]})
    return queue


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Project directory")
    parser.add_argument("--file", help="Check a single test file (path relative to project)")
    parser.add_argument("--strict", action="store_true", help="Use strict missing-module checks")
    parser.add_argument("--api-summary", action="store_true", help="Print public API summary instead")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")
    args = parser.parse_args(argv)

    try:
        root = project_root(args.project)
        if args.api_summary:
            summary = api_summary(root)
            if args.as_json:
                print(json.dumps({"api_summary": summary}))
            else:
                print(summary or "(no source modules with a public API)")
            return 0
        if args.file:
            modules = scan_project(root)
            content = read_file(root, args.file)
            issues = check_test_source(args.file, content, modules, strict=args.strict)
        else:
            issues = check_project(root)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(
            json.dumps(
                {
                    "passed": not issues,
                    "issues": [issue.to_dict() for issue in issues],
                    "repair_queue": build_coherence_queue(issues),
                },
                indent=2,
            )
        )
    elif issues:
        print("Coherence issues:")
        print(format_issues(issues, limit=100))
    else:
        print("Coherence passed")
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
