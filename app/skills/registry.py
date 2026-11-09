"""Load distilled engineering-skill cards and render them for prompts.

The full upstream skills live in ``vendored/`` for provenance but are far too
large for a single-file generation prompt. Runtime uses the compact cards in
``cards/`` and a hard character budget so a skill can never crowd out the task,
the source API or the existing files.
"""

from functools import cache
from pathlib import Path

from app.core.config import settings

CARD_DIR = Path(__file__).parent / "cards"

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

MIN_CARD_BUDGET = 80


def has_card(skill_id: str) -> bool:
    return skill_id.replace("-", "").isalnum() and (CARD_DIR / f"{skill_id}.md").is_file()


@cache
def skill_card(skill_id: str) -> str:
    """Return one distilled card, or raise ``KeyError`` for an unknown id."""
    if not has_card(skill_id):
        raise KeyError(f"unknown skill {skill_id!r}")
    return (CARD_DIR / f"{skill_id}.md").read_text(encoding="utf-8").strip()


def _title(skill_id: str) -> str:
    return TITLES.get(skill_id, skill_id.replace("-", " ").title())


def render_skills(
    skill_ids: tuple[str, ...] | list[str],
    max_chars: int | None = None,
    per_card_chars: int | None = None,
) -> str:
    """Render selected cards within a total budget. Unknown ids are skipped."""
    if not settings.skills_enabled or not skill_ids:
        return ""
    total = settings.skills_max_chars if max_chars is None else max_chars
    per_card = settings.skills_card_chars if per_card_chars is None else per_card_chars
    ids = [skill_id for skill_id in skill_ids if has_card(skill_id)]
    if not ids or total <= 0:
        return ""

    # Split the budget evenly so the last skill is not cut off entirely.
    budget = min(per_card, total // len(ids))
    if budget < MIN_CARD_BUDGET:
        return ""

    blocks: list[str] = []
    for skill_id in ids:
        body = skill_card(skill_id)
        if len(body) > budget:
            body = body[: budget - 3].rstrip() + "..."
        blocks.append(f"### {_title(skill_id)}\n{body}")

    text = "Apply these engineering skills while doing the work:\n\n" + "\n\n".join(blocks)
    return text[:total]
