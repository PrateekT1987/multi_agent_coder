from pathlib import Path

from app.core.config import settings

WORKSPACE = settings.workspace_dir.resolve()

IGNORED_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".git", "node_modules", ".mypy_cache"}
BINARY_SUFFIXES = {
    ".db",
    ".sqlite",
    ".sqlite3",
    ".pyc",
    ".pyo",
    ".so",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".pdf",
    ".zip",
    ".gz",
    ".whl",
    ".egg",
    ".lock",
}


def get_project_root(project_name: str, create: bool = True) -> Path:
    safe_name = "".join(c for c in project_name if c.isalnum() or c in "-_").strip() or "project"
    root = (WORKSPACE / safe_name).resolve()
    if not root.is_relative_to(WORKSPACE):
        raise ValueError("Invalid project name")
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def safe_path(project_name: str, relative_path: str) -> Path:
    root = get_project_root(project_name, create=False)
    target = (root / relative_path).resolve()
    # is_relative_to, not startswith: "/ws/demo-evil" must not pass a "/ws/demo" prefix check
    if not target.is_relative_to(root):
        raise ValueError(f"Path traversal blocked: {relative_path}")
    return target


def write_file(project_name: str, path: str, content: str) -> str:
    fp = safe_path(project_name, path)
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(content, encoding="utf-8")
    return f"Wrote {project_name}/{path} ({len(content)} chars)"


def read_file(project_name: str, path: str) -> str:
    fp = safe_path(project_name, path)
    if not fp.exists():
        return ""
    return fp.read_text(encoding="utf-8", errors="replace")


def list_files(project_name: str) -> list[str]:
    root = get_project_root(project_name, create=False)
    if not root.is_dir():
        return []
    files = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if any(part in IGNORED_DIRS for part in p.relative_to(root).parts):
            continue
        files.append(str(p.relative_to(root)))
    return sorted(files)


def _is_binary(path: Path) -> bool:
    if path.suffix.lower() in BINARY_SUFFIXES:
        return True
    try:
        with path.open("rb") as fh:
            return b"\x00" in fh.read(2048)
    except OSError:
        return True


def get_all_files_content(project_name: str, max_chars=15000) -> str:
    root = get_project_root(project_name)
    out = []
    total = 0
    for f in list_files(project_name):
        if f.startswith("."):
            continue
        fp = root / f
        if _is_binary(fp):
            continue
        try:
            content = read_file(project_name, f)
        except OSError:
            continue
        chunk = f"\n--- FILE: {f} ---\n{content[:3000]}"
        if total + len(chunk) > max_chars:
            break
        out.append(chunk)
        total += len(chunk)
    return "\n".join(out)
