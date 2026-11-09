"""Deterministic skill routing: node + task + file path -> skill ids.

The upstream catalog expects an interactive agent to choose a skill from
``description`` metadata. This pipeline has no tool access and no second turn,
so routing is a pure function that tests can pin exactly. It is intentionally
small: only the skills that change how the coder, reviewer or tester behaves
for the current artifact are selected.
"""

import re
from dataclasses import dataclass

API_MARKERS = re.compile(r"\b(api|rest|endpoint|endpoints|fastapi|flask|http)\b", re.IGNORECASE)

DOC_SUFFIXES = (".md", ".txt", ".json", ".toml", ".ini", ".cfg", ".yml", ".yaml")
CI_NAMES = ("dockerfile", "docker-compose", "makefile", "justfile", "tox.ini")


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
