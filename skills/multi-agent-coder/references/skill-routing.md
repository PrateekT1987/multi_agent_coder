# Deterministic skill routing

`skill_guidance.py` is a pure function from `(node, task, file_path, repairing)`
to engineering-skill cards. It mirrors `app/skills/router.py` and never calls a
model or executes upstream hooks.

## Routing table

| Node | Condition | Cards |
| --- | --- | --- |
| `planner` | always | `spec-driven-development`, `planning-and-task-breakdown`, `constraint-driven-development` |
| `coder` | test file (`tests/*.py`, `test_*.py`) | `test-driven-development` |
| `coder` | CI file (`Dockerfile`, `docker-compose*`, `Makefile`, `justfile`, `tox.ini`, `.github/workflows/*`, `ci/*`) | `ci-cd-and-automation` |
| `coder` | doc/config suffix (`.md`, `.txt`, `.json`, `.toml`, `.ini`, `.cfg`, `.yml`, `.yaml`) | none |
| `coder` | source file | `incremental-implementation`, `security-and-hardening`, plus `api-and-interface-design` when the task mentions api/rest/endpoint/fastapi/flask/http |
| `reviewer` | test file | `code-review-and-quality`, `test-driven-development` |
| `reviewer` | `.py` source file | `code-review-and-quality`, `security-and-hardening` |
| `reviewer` | other file | `code-review-and-quality` |
| `tester` | repairing | `debugging-and-error-recovery`, `test-driven-development` |
| `tester` | first pass | `test-driven-development` |

## Usage

```bash
# IDs only
python <toolkit>/scripts/skill_guidance.py --node coder --task "Build a FastAPI URL shortener" --file src/main.py --ids-only

# Rendered guidance within budget (defaults: 2000 total, 700 per card)
python <toolkit>/scripts/skill_guidance.py --node coder --task "Build a FastAPI URL shortener" --file src/main.py --render

# JSON for an agent or script
python <toolkit>/scripts/skill_guidance.py --node tester --repairing --json
```

The 10 cards live in `agentic-delivery-toolkit/cards/` and are copied into the
stage skill `references/` directories for standalone readability. They are
distilled from `addyosmani/agent-skills` at commit
`301b02b12bff98e4688e6984af6556802322bbde` (MIT). See `skills/UPSTREAM.md`.
