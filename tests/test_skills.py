"""Deterministic skill routing and the budgeted prompt renderer."""

from pathlib import Path

import pytest

from app.core.config import settings
from app.skills import registry, router
from app.skills.router import SkillContext, select_skills

CARD_DIR = Path(registry.__file__).parent / "cards"


def test_all_vendored_skills_have_a_distilled_card():
    cards = sorted(path.stem for path in CARD_DIR.glob("*.md"))
    assert len(cards) == 10
    for skill_id in cards:
        body = registry.skill_card(skill_id)
        assert body, skill_id
        assert len(body) < settings.skills_card_chars, skill_id


def test_planner_gets_spec_planning_and_constraints():
    skills = select_skills(SkillContext(node="planner", task="build a CLI"))
    assert skills == (
        "spec-driven-development",
        "planning-and-task-breakdown",
        "constraint-driven-development",
    )


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("tests/test_main.py", ("test-driven-development",)),
        ("Dockerfile", ("ci-cd-and-automation",)),
        (".github/workflows/ci.yml", ("ci-cd-and-automation",)),
        ("README.md", ()),
        ("requirements.txt", ()),
    ],
)
def test_coder_routes_by_artifact(path, expected):
    assert select_skills(SkillContext(node="coder", task="build it", file_path=path)) == expected


def test_coder_adds_api_design_only_for_api_tasks():
    with_api = select_skills(
        SkillContext(node="coder", task="Build a REST API for tasks", file_path="src/main.py")
    )
    without_api = select_skills(
        SkillContext(node="coder", task="Build a CLI for tasks", file_path="src/main.py")
    )

    assert "api-and-interface-design" in with_api
    assert with_api[:2] == ("incremental-implementation", "security-and-hardening")
    assert "api-and-interface-design" not in without_api


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("tests/test_main.py", ("code-review-and-quality", "test-driven-development")),
        ("src/main.py", ("code-review-and-quality", "security-and-hardening")),
        ("README.md", ("code-review-and-quality",)),
    ],
)
def test_reviewer_routes_by_artifact(path, expected):
    assert select_skills(SkillContext(node="reviewer", file_path=path)) == expected


def test_tester_routes_repairs_to_debugging():
    assert select_skills(SkillContext(node="tester")) == ("test-driven-development",)
    assert select_skills(SkillContext(node="tester", repairing=True)) == (
        "debugging-and-error-recovery",
        "test-driven-development",
    )


def test_unknown_node_gets_no_skills():
    assert select_skills(SkillContext(node="mystery", file_path="src/main.py")) == ()


def test_render_uses_the_card_text_and_titles():
    text = registry.render_skills(["test-driven-development"])

    assert text.startswith("Apply these engineering skills")
    assert "### Test-Driven Development" in text
    assert "Tests are proof, not decoration" in text
    assert len(text) <= settings.skills_max_chars


def test_render_skips_unknown_ids_and_empty_selections():
    assert registry.render_skills(["not-a-skill"]) == ""
    assert registry.render_skills([]) == ""


def test_render_respects_the_hard_budget():
    text = registry.render_skills(
        ["test-driven-development", "security-and-hardening"], max_chars=500, per_card_chars=400
    )

    assert len(text) <= 500
    assert "### Test-Driven Development" in text
    assert "### Security and Hardening" in text


def test_render_returns_nothing_when_the_split_budget_is_too_small():
    assert registry.render_skills(["test-driven-development", "security-and-hardening"], max_chars=100) == ""


def test_skills_can_be_disabled(monkeypatch):
    monkeypatch.setattr(settings, "skills_enabled", False)

    assert registry.render_skills(["test-driven-development"]) == ""


def test_router_does_not_call_the_network_or_run_code():
    # Pure routing: same inputs, same tuple, no side effects.
    ctx = SkillContext(node="coder", task="Build a REST API", file_path="src/main.py")
    assert select_skills(ctx) == select_skills(ctx)
    assert not hasattr(router, "requests")
