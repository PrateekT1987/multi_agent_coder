"""Shared filesystem helpers for the standalone delivery-toolkit scripts.

These scripts are intentionally stdlib-only so they work inside any coding
agent's environment without installing this repository's Python dependencies.
"""

from __future__ import annotations

import json
from pathlib import Path

IGNORED_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".git",
    ".mypy_cache",
    ".venv",
    "node_modules",
}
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


def project_root(project: str | Path) -> Path:
    """Resolve a project directory and refuse paths that are not directories."""
    root = Path(project).expanduser().resolve()
    if not root.exists():
        raise ValueError(f"Project directory does not exist: {root}")
    if not root.is_dir():
        raise ValueError(f"Project path is not a directory: {root}")
    return root


def safe_path(root: Path, relative_path: str) -> Path:
    """Resolve ``relative_path`` inside ``root``; block traversal."""
    target = (root / relative_path).resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"Path traversal blocked: {relative_path}")
    return target


def list_files(project: str | Path) -> list[str]:
    """Return sorted project-relative file paths, skipping caches and VCS dirs."""
    root = project_root(project)
    files: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in IGNORED_DIRS for part in rel.parts):
            continue
        files.append(rel.as_posix())
    return sorted(files)


def read_file(project: str | Path, relative_path: str) -> str:
    root = project_root(project)
    path = safe_path(root, relative_path)
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def write_file(project: str | Path, relative_path: str, content: str) -> Path:
    root = project_root(project)
    path = safe_path(root, relative_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def load_manifest(path: str | None) -> list[dict]:
    """Load a JSON manifest: a list of {path, purpose} or an object with ``file_manifest``."""
    if not path:
        return []
    data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("file_manifest", [])
    if not isinstance(data, list):
        return []
    out: list[dict] = []
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].strip():
            out.append({"path": item["path"].strip(), "purpose": str(item.get("purpose", ""))})
        elif isinstance(item, str) and item.strip():
            out.append({"path": item.strip(), "purpose": ""})
    return out
