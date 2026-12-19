#!/usr/bin/env python3
"""Install the portable Agent Skills suite for Claude Code, Cursor, Copilot, and others.

Examples:
    python scripts/install_skills.py --agent claude --scope user
    python scripts/install_skills.py --agent cursor --scope project --project .
    python scripts/install_skills.py --agent copilot --scope project --project .
    python scripts/install_skills.py --agent generic --scope user
    python scripts/install_skills.py --agent all --scope project --project .
    python scripts/install_skills.py --list

The skills use the open Agent Skills format (``SKILL.md`` + resources) so the
same source tree installs into each agent's native skill directory.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SKILLS_DIR = REPO_ROOT / "skills"

# agent -> (project relative path, user home relative path)
AGENT_TARGETS = {
    "claude": (Path(".claude/skills"), Path(".claude/skills")),
    "cursor": (Path(".cursor/skills"), Path(".cursor/skills")),
    "copilot": (Path(".github/skills"), Path(".copilot/skills")),
    "codex": (Path(".codex/skills"), Path(".codex/skills")),
    "generic": (Path(".agents/skills"), Path(".agents/skills")),
    "agents": (Path(".agents/skills"), Path(".agents/skills")),
}
ALL_AGENTS = ("claude", "cursor", "copilot", "codex", "generic")
SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def _parse_inline_list(value: str) -> list[str]:
    inner = value.strip()[1:-1].strip()
    if not inner:
        return []
    items: list[str] = []
    current: list[str] = []
    quote = ""
    for char in inner:
        if quote:
            current.append(char)
            if char == quote:
                quote = ""
        elif char in {"'", '"'}:
            quote = char
            current.append(char)
        elif char == ",":
            items.append(_unquote("".join(current)))
            current = []
        else:
            current.append(char)
    if current:
        items.append(_unquote("".join(current)))
    return [item for item in items if item]


def parse_frontmatter(text: str) -> dict[str, object]:
    """Parse simple YAML frontmatter: scalar fields and block or inline lists."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    data: dict[str, object] = {}
    index = 1
    while index < len(lines):
        line = lines[index]
        index += 1
        if line.strip() == "---":
            break
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            data[key] = _parse_inline_list(value)
        elif value:
            data[key] = _unquote(value)
        else:
            items: list[str] = []
            while index < len(lines):
                child = lines[index]
                stripped = child.strip()
                if not stripped:
                    index += 1
                    continue
                if stripped.startswith("- "):
                    items.append(_unquote(stripped[2:]))
                    index += 1
                    continue
                break
            data[key] = items if items else ""
    return data


def discover_skills(skills_dir: Path) -> list[Path]:
    if not skills_dir.is_dir():
        raise ValueError(f"Skills directory not found: {skills_dir}")
    return sorted(
        path
        for path in skills_dir.iterdir()
        if path.is_dir() and (path / "SKILL.md").is_file() and not path.name.startswith(".")
    )


def validate_skill(skill_dir: Path) -> list[str]:
    """Return validation errors for one skill directory."""
    errors: list[str] = []
    name = skill_dir.name
    if not SKILL_NAME_RE.match(name) or len(name) > 64:
        errors.append(f"{name}: directory name must be lowercase-hyphenated and <=64 chars")
    meta = parse_frontmatter((skill_dir / "SKILL.md").read_text(encoding="utf-8"))
    if not meta.get("name"):
        errors.append(f"{name}: SKILL.md frontmatter is missing name")
    elif meta["name"] != name:
        errors.append(f"{name}: frontmatter name {meta['name']!r} must match directory name")
    if not meta.get("description"):
        errors.append(f"{name}: SKILL.md frontmatter is missing description")
    elif not isinstance(meta["description"], str) or len(meta["description"]) > 1024:
        errors.append(f"{name}: description must be a string of at most 1024 characters")
    for field in ("license", "version"):
        value = meta.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{name}: SKILL.md frontmatter is missing {field}")
    for field, maximum in (("tags", 10), ("use_cases", 8)):
        value = meta.get(field)
        if not isinstance(value, list) or not value:
            errors.append(f"{name}: SKILL.md frontmatter must include a non-empty {field} list")
        elif len(value) > maximum:
            errors.append(f"{name}: {field} exceeds {maximum} items")
    return errors


def target_for(agent: str, scope: str, project: Path) -> Path:
    project_rel, user_rel = AGENT_TARGETS[agent]
    if scope == "user":
        return Path.home() / user_rel
    return project.resolve() / project_rel


def install_skills(
    source_dir: Path,
    targets: list[Path],
    *,
    selected: list[str] | None = None,
    link: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> dict:
    """Copy or symlink skill directories into each target root."""
    skill_dirs = discover_skills(source_dir)
    if selected:
        wanted = set(selected)
        unknown = wanted - {path.name for path in skill_dirs}
        if unknown:
            raise ValueError(f"Unknown skill(s): {', '.join(sorted(unknown))}")
        skill_dirs = [path for path in skill_dirs if path.name in wanted]
    if not skill_dirs:
        raise ValueError("No skills selected")

    errors = [error for skill in skill_dirs for error in validate_skill(skill)]
    if errors:
        raise ValueError("Invalid skill package:\n" + "\n".join(errors))

    conflicts: list[Path] = []
    for target in targets:
        for skill in skill_dirs:
            destination = target / skill.name
            if destination.exists() or destination.is_symlink():
                conflicts.append(destination)
    if conflicts and not force and not dry_run:
        raise FileExistsError(
            "Refusing to overwrite existing skill(s):\n"
            + "\n".join(f"  {path}" for path in conflicts)
            + "\nRe-run with --force to replace them."
        )

    actions: list[dict] = []
    for target in targets:
        for skill in skill_dirs:
            destination = target / skill.name
            action = {
                "target": str(target),
                "skill": skill.name,
                "destination": str(destination),
                "mode": "link" if link else "copy",
                "replaced": destination.exists() or destination.is_symlink(),
            }
            actions.append(action)
            if dry_run:
                continue
            target.mkdir(parents=True, exist_ok=True)
            if destination.exists() or destination.is_symlink():
                if destination.is_dir() and not destination.is_symlink():
                    shutil.rmtree(destination)
                else:
                    destination.unlink()
            if link:
                destination.symlink_to(skill.resolve(), target_is_directory=True)
            else:
                shutil.copytree(skill, destination, ignore=IGNORE)
    return {"actions": actions, "dry_run": dry_run}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--agent",
        action="append",
        choices=[*AGENT_TARGETS, "all"],
        help="Agent target (repeatable). Default: claude",
    )
    parser.add_argument("--scope", choices=["project", "user"], default="project", help="Install scope")
    parser.add_argument("--project", default=".", help="Project root for --scope project")
    parser.add_argument("--target-dir", help="Explicit skills directory (overrides --agent/--scope)")
    parser.add_argument("--skill", action="append", help="Install only these skill name(s) (repeatable)")
    parser.add_argument("--link", action="store_true", help="Symlink skills instead of copying")
    parser.add_argument("--force", action="store_true", help="Replace existing installed skills")
    parser.add_argument("--dry-run", action="store_true", help="Print actions without writing")
    parser.add_argument("--list", action="store_true", help="List available skills and exit")
    parser.add_argument("--source", default=str(DEFAULT_SKILLS_DIR), help="Skill source directory")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")
    args = parser.parse_args(argv)

    source_dir = Path(args.source).expanduser().resolve()
    try:
        skill_dirs = discover_skills(source_dir)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.list:
        rows = []
        for skill in skill_dirs:
            meta = parse_frontmatter((skill / "SKILL.md").read_text(encoding="utf-8"))
            rows.append({"name": skill.name, "description": meta.get("description", "")})
        if args.as_json:
            import json

            print(json.dumps(rows, indent=2))
        else:
            for row in rows:
                print(f"{row['name']}: {row['description']}")
        return 0

    agents = args.agent or ["claude"]
    if "all" in agents:
        agents = list(ALL_AGENTS)
    # Preserve order while removing duplicates (for example generic + agents).
    unique_agents: list[str] = []
    for agent in agents:
        if agent not in unique_agents:
            unique_agents.append(agent)

    if args.target_dir:
        targets = [Path(args.target_dir).expanduser().resolve()]
    else:
        project = Path(args.project).expanduser().resolve()
        targets = []
        for agent in unique_agents:
            target = target_for(agent, args.scope, project)
            if target not in targets:
                targets.append(target)

    selected: list[str] | None = None
    if args.skill:
        selected = [name for item in args.skill for name in item.split(",") if name.strip()]

    try:
        result = install_skills(
            source_dir,
            targets,
            selected=selected,
            link=args.link,
            force=args.force,
            dry_run=args.dry_run,
        )
    except (ValueError, FileExistsError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        import json

        print(json.dumps(result, indent=2))
    else:
        prefix = "would " if args.dry_run else ""
        for action in result["actions"]:
            verb = f"{prefix}{'link' if action['mode'] == 'link' else 'copy'}"
            replaced = " (replace)" if action["replaced"] else ""
            print(f"{verb} {action['skill']} -> {action['destination']}{replaced}")
        print(
            f"{len(result['actions'])} action(s) across {len(targets)} target(s)"
            + (" [dry run]" if args.dry_run else "")
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
