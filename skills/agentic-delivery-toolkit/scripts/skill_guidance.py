#!/usr/bin/env python3
"""Deterministic skill routing and card rendering for the delivery workflow.

Ports ``app/skills/router.py`` and ``app/skills/registry.py``. Routing maps a
workflow node, task and file path to the engineering cards that apply, with no
model call and no upstream hook execution. Rendering stays inside a hard
character budget so guidance never crowds out the task or source API.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
TOOLKIT_DIR = SCRIPT_DIR.parent
CARD_DIR = TOOLKIT_DIR / "cards"

API_MARKERS = re.compile(r"\b(api|rest|endpoint|endpoints|fastapi|flask|http)\b", re.IGNORECASE)

DOC_SUFFIXES = (".md", ".txt", ".json", ".toml", ".ini", ".cfg", ".yml", ".yaml")
CI_NAMES = ("dockerfile", "docker-compose", "makefile", "justfile", "tox.ini")

MIN_CARD_BUDGET = 80

TITLES = {
    "api-and-interface-design": "API and Interface Design",
    "ci-cd-and-automation": "CI/CD and Automation",
    "code-review-and-quality": "Code Review and Quality",
    "constraint-driven-development": "Constraint-Driven Development",
    "debugging-and-error-recovery": "Debugging and Error Recovery",
    "incremental-implementation": "Incremental Implementation",
    "planning-and-task-breakdown": "Planning and Task Breakdown",
    "security-and-hardening": "Security and Hardening",
    "spec-driven-development": "Spec-Driven Development",
    "test-driven-development": "Test-Driven Development",
}


@dataclass(frozen=True)
class SkillContext:
    node: str
    task: str = ""
    file_path: str = ""
    repairing: bool = False


def _is_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (path.startswith("tests/") and name.endswith(".py")) or (
        name.startswith("test_") and name.endswith(".py")
    )


def _is_ci(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (
        name in CI_NAMES
        or name.startswith("docker-compose")
        or path.startswith((".github/workflows/", "ci/"))
    )


def select_skills(ctx: SkillContext) -> tuple[str, ...]:
    """Return the ordered skill ids that apply to this exact step."""
    path = (ctx.file_path or "").replace("\\", "/").lower()
    node = ctx.node

    if node == "planner":
        return (
            "spec-driven-development",
            "planning-and-task-breakdown",
            "constraint-driven-development",
        )

    if node == "coder":
        if _is_test(path):
            return ("test-driven-development",)
        if _is_ci(path):
            return ("ci-cd-and-automation",)
        if path.endswith(DOC_SUFFIXES):
            return ()
        skills = ["incremental-implementation", "security-and-hardening"]
        if API_MARKERS.search(ctx.task or ""):
            skills.append("api-and-interface-design")
        return tuple(skills)

    if node == "reviewer":
        if _is_test(path):
            return ("code-review-and-quality", "test-driven-development")
        if path.endswith(".py"):
            return ("code-review-and-quality", "security-and-hardening")
        return ("code-review-and-quality",)

    if node == "tester":
        if ctx.repairing:
            return ("debugging-and-error-recovery", "test-driven-development")
        return ("test-driven-development",)

    return ()


def has_card(skill_id: str) -> bool:
    return skill_id.replace("-", "").isalnum() and (CARD_DIR / f"{skill_id}.md").is_file()


def load_card(skill_id: str) -> str:
    if not has_card(skill_id):
        raise KeyError(f"unknown skill {skill_id!r}")
    return (CARD_DIR / f"{skill_id}.md").read_text(encoding="utf-8").strip()


def _title(skill_id: str) -> str:
    return TITLES.get(skill_id, skill_id.replace("-", " ").title())


def render_skills(
    skill_ids: tuple[str, ...] | list[str],
    max_chars: int = 2000,
    per_card_chars: int = 700,
    *,
    enabled: bool = True,
) -> str:
    """Render selected cards within a total budget. Unknown ids are skipped."""
    if not enabled or not skill_ids:
        return ""
    ids = [skill_id for skill_id in skill_ids if has_card(skill_id)]
    if not ids or max_chars <= 0:
        return ""

    budget = min(per_card_chars, max_chars // len(ids))
    if budget < MIN_CARD_BUDGET:
        return ""

    blocks: list[str] = []
    for skill_id in ids:
        body = load_card(skill_id)
        if len(body) > budget:
            body = body[: budget - 3].rstrip() + "..."
        blocks.append(f"### {_title(skill_id)}\n{body}")

    text = "Apply these engineering skills while doing the work:\n\n" + "\n\n".join(blocks)
    return text[:max_chars]


def render_for_context(
    node: str,
    *,
    task: str = "",
    file_path: str = "",
    repairing: bool = False,
    max_chars: int = 2000,
    per_card_chars: int = 700,
) -> tuple[tuple[str, ...], str]:
    ids = select_skills(SkillContext(node=node, task=task, file_path=file_path, repairing=repairing))
    return ids, render_skills(ids, max_chars=max_chars, per_card_chars=per_card_chars)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", default="planner", help="planner|coder|reviewer|tester")
    parser.add_argument("--task", default="", help="Task text")
    parser.add_argument("--file", default="", help="File path being worked on")
    parser.add_argument("--repairing", action="store_true", help="Repair/retry pass")
    parser.add_argument("--max-chars", type=int, default=2000, help="Total guidance budget")
    parser.add_argument("--card-chars", type=int, default=700, help="Per-card budget")
    parser.add_argument("--render", action="store_true", help="Print rendered guidance (default)")
    parser.add_argument("--ids-only", action="store_true", help="Print skill ids only")
    parser.add_argument("--list", action="store_true", help="List available cards")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")
    args = parser.parse_args(argv)

    if args.list:
        cards = sorted(path.stem for path in CARD_DIR.glob("*.md"))
        if args.as_json:
            print(json.dumps({"cards": cards}, indent=2))
        else:
            print("\n".join(cards))
        return 0

    ids, rendered = render_for_context(
        args.node,
        task=args.task,
        file_path=args.file,
        repairing=args.repairing,
        max_chars=args.max_chars,
        per_card_chars=args.card_chars,
    )
    if args.as_json:
        print(json.dumps({"skills": list(ids), "guidance": rendered}, indent=2))
    elif args.ids_only:
        print(" ".join(ids))
    else:
        print(rendered or "(no skills selected)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
