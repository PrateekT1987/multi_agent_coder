#!/usr/bin/env python3
"""Build a deterministic, clean ZIP of the ``skills/`` tree for Agensi.

The archive contains one top-level ``skills/`` folder with only text/code files,
normalized file modes, fixed timestamps, and sorted entries. Caches, VCS
metadata, secrets, hidden OS files, symlinks, and executable file types are
excluded or rejected so the upload passes the marketplace file checks.

Examples:
    python scripts/package_skills.py
    python scripts/package_skills.py --output dist/multi-agent-coder-skills.zip --json
    python scripts/package_skills.py --check
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE_DIR = REPO_ROOT / "skills"
DEFAULT_OUTPUT = REPO_ROOT / "dist" / "multi-agent-coder-skills.zip"
TOP_LEVEL = "skills"
MAX_SCRIPT_BYTES = 20_000
MAX_FILES = 1000
MAX_UNCOMPRESSED = 50 * 1024 * 1024
FIXED_DATE = (2020, 1, 1, 0, 0, 0)
FILE_MODE = 0o100644

SKIPPED_DIRS = {
    "__pycache__",
    ".git",
    ".hg",
    ".svn",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".venv",
    "venv",
    "node_modules",
    "site-packages",
    "__MACOSX",
}
SKIPPED_NAMES = {".DS_Store", ".env", "Thumbs.db"}
SKIPPED_SUFFIXES = {".pyc", ".pyo", ".pyd", ".swp", ".swo", ".tmp"}
EXECUTABLE_SUFFIXES = {
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".bin",
    ".app",
    ".dmg",
    ".msi",
    ".deb",
    ".rpm",
    ".wasm",
    ".class",
    ".jar",
    ".war",
}

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from install_skills import discover_skills, validate_skill


def _excluded(relative: Path) -> bool:
    if any(part in SKIPPED_DIRS or part.startswith(".") for part in relative.parts):
        return True
    name = relative.name
    if name in SKIPPED_NAMES or name.startswith("._"):
        return True
    return relative.suffix.lower() in SKIPPED_SUFFIXES


def collect_files(source_dir: Path) -> list[Path]:
    """Return sorted package-relative files, skipping caches and OS junk."""
    source = source_dir.expanduser().resolve()
    if not source.is_dir():
        raise ValueError(f"Skills directory not found: {source}")
    files: list[Path] = []
    for root, dirs, names in os.walk(source):
        dirs[:] = sorted(
            name
            for name in dirs
            if name not in SKIPPED_DIRS and not name.startswith(".") and name != "__MACOSX"
        )
        root_path = Path(root)
        for name in sorted(names):
            path = root_path / name
            relative = path.relative_to(source)
            if _excluded(relative):
                continue
            if path.is_symlink():
                raise ValueError(f"Symlinks are not allowed in the package: {relative.as_posix()}")
            if not path.is_file():
                continue
            if relative.suffix.lower() in EXECUTABLE_SUFFIXES:
                raise ValueError(f"Executable file type is not allowed: {relative.as_posix()}")
            files.append(relative)
    return sorted(files, key=lambda item: item.as_posix())


def validate_source(source_dir: Path) -> list[str]:
    """Validate skill metadata, standalone scripts, and package limits."""
    source = source_dir.expanduser().resolve()
    skill_dirs = discover_skills(source)
    if not skill_dirs:
        raise ValueError(f"No SKILL.md folders found under {source}")
    errors = [error for skill in skill_dirs for error in validate_skill(skill)]
    files = collect_files(source)
    if len(files) > MAX_FILES:
        errors.append(f"package has {len(files)} files; limit is {MAX_FILES}")
    total = 0
    for relative in files:
        path = source / relative
        size = path.stat().st_size
        total += size
        if "scripts" in relative.parts and relative.suffix == ".py" and size > MAX_SCRIPT_BYTES:
            errors.append(
                f"{relative.as_posix()}: {size} bytes exceeds the {MAX_SCRIPT_BYTES}-byte script limit"
            )
        if size > MAX_UNCOMPRESSED:
            errors.append(f"{relative.as_posix()}: file exceeds the 50 MB package limit")
    if total > MAX_UNCOMPRESSED:
        errors.append(f"uncompressed package is {total} bytes; limit is {MAX_UNCOMPRESSED}")
    return errors


def archive_bytes(source_dir: Path) -> tuple[bytes, list[str]]:
    """Build the deterministic ZIP in memory and return (bytes, entry names)."""
    source = source_dir.expanduser().resolve()
    errors = validate_source(source)
    if errors:
        raise ValueError("Invalid skill package:\n" + "\n".join(errors))
    files = collect_files(source)
    buffer = io.BytesIO()
    names: list[str] = []
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for relative in files:
            arcname = f"{TOP_LEVEL}/{relative.as_posix()}"
            info = zipfile.ZipInfo(arcname, date_time=FIXED_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = FILE_MODE << 16
            data = (source / relative).read_bytes()
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
            names.append(arcname)
    return buffer.getvalue(), names


def build_package(source_dir: Path = DEFAULT_SOURCE_DIR, output: Path = DEFAULT_OUTPUT) -> dict:
    """Write the clean ZIP and return a summary dictionary."""
    data, names = archive_bytes(source_dir)
    destination = output.expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)
    return {
        "output": str(destination),
        "files": len(names),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "entries": names,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--source", default=str(DEFAULT_SOURCE_DIR), help="Skill source directory")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="Destination ZIP path")
    parser.add_argument("--check", action="store_true", help="Verify the existing ZIP is current")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")
    args = parser.parse_args(argv)
    source = Path(args.source).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()
    try:
        if args.check:
            data, names = archive_bytes(source)
            if not output.is_file() or output.read_bytes() != data:
                print(f"error: {output} is missing or out of date", file=sys.stderr)
                return 1
            summary = {
                "output": str(output),
                "files": len(names),
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "entries": names,
            }
        else:
            summary = build_package(source, output)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(summary, indent=2))
    else:
        verb = "verified" if args.check else "wrote"
        print(f"{verb} {summary['output']} ({summary['files']} files, {summary['bytes']} bytes)")
        print(f"sha256 {summary['sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
