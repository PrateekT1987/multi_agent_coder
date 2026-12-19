# Installable agent skills

This repository packages its workflows, prompts, engineering-skill cards, and
deterministic tools as a portable Agent Skills suite.
The same `skills/` tree installs into Claude Code, Cursor, GitHub Copilot, and
any other agent that discovers `SKILL.md` folders under `.agents/skills`.

The suite covers the whole job from **finding and validating data** through
**spec/plan -> implementation -> review -> gates -> sandboxed acceptance
tests -> repair -> delivery**, combining instructions with executable tools so
the agent is not relying on model judgment for checks that can be exact.

## Suite layout

```
skills/
├── multi-agent-coder/           # end-to-end orchestrator workflow
├── discover-data-sources/      # find/verify/license/profile/document data
├── spec-and-plan/              # one-page spec, constraints, file manifest, planner prompt
├── implement-incrementally/    # coder workflow, API/security cards, coder prompt
├── review-and-harden/          # reviewer workflow, review/security cards, reviewer prompt
├── verify-and-repair/          # TDD/debugging, tester prompt, verification loop
├── deliver-result/             # DoD, CI/CD, README/Dockerfile/report checklist
└── agentic-delivery-toolkit/   # stdlib-only tool scripts + 10 engineering cards
```

Each skill contains `SKILL.md` plus optional `references/`, `assets/`, and
`scripts/` resources loaded progressively. The four prompt templates match
`app/agents/prompts.py`; the 10 cards match `app/skills/cards/`.

### Deterministic tools

Located in `skills/agentic-delivery-toolkit/scripts/` (plus
`skills/discover-data-sources/scripts/profile_data.py`):

| Tool | Purpose |
| --- | --- |
| `skill_guidance.py` | Deterministic node/task/file -> skill-card routing and budgeted rendering |
| `check_coherence.py` | AST test/source coherence: imports, signatures, mock targets, undefined globals, test design, `--api-summary` |
| `check_gates.py` | Static security pass + definition-of-done gate with repair queue |
| `generate_acceptance.py` | Deterministic read-only CLI acceptance tests from the task spec |
| `repair_queue.py` | Map test/sandbox logs to files to repair; acceptance failures -> app entry point |
| `run_sandbox.py` | Locked-down Docker test runner (no host fallback, offline test phase, non-root, cap-drop, read-only root, caps) |
| `validate_delivery.py` | One-shot validation: optional acceptance generation, syntax, coherence, gates, merged repair queue, optional sandbox run |
| `profile_data.py` | Profile CSV/TSV/JSON/JSONL/text or URL: rows, schema, inferred types, nulls, sample, hash |

All scripts are Python standard library only (`run_sandbox.py` invokes the
`docker` CLI). They work outside this repository's Python environment.

## Install

Use the installer script from the repository root:

```bash
# Claude Code (user scope: ~/.claude/skills)
python scripts/install_skills.py --agent claude --scope user

# Cursor (project scope: <project>/.cursor/skills)
python scripts/install_skills.py --agent cursor --scope project --project /path/to/project

# GitHub Copilot (project scope: <project>/.github/skills)
python scripts/install_skills.py --agent copilot --scope project --project /path/to/project

# Other agents that read .agents/skills (project) or ~/.agents/skills (user)
python scripts/install_skills.py --agent generic --scope user

# Install into every supported agent directory in a project
python scripts/install_skills.py --agent all --scope project --project /path/to/project
```

Target directories by agent:

| Agent | Project scope | User scope |
| --- | --- | --- |
| Claude Code | `.claude/skills/` | `~/.claude/skills/` |
| Cursor | `.cursor/skills/` (also reads `.agents/skills/`) | `~/.cursor/skills/` (also reads `~/.agents/skills/`) |
| GitHub Copilot | `.github/skills/` (also reads `.claude/skills/`, `.agents/skills/`) | `~/.copilot/skills/` (also reads `~/.agents/skills/`) |
| Codex / compatible | `.codex/skills/` | `~/.codex/skills/` |
| Generic Agent Skills | `.agents/skills/` | `~/.agents/skills/` |

Installer options:

```text
--agent {claude,cursor,copilot,codex,generic,agents,all}   repeatable; default claude
--scope {project,user}                                      default project
--project PATH                                              project root for project scope
--target-dir PATH                                           explicit skills directory
--skill NAME                                                install only selected skill(s)
--link                                                      symlink skill dirs instead of copying
--force                                                     replace existing installs
--dry-run                                                   show actions without writing
--list [--json]                                             list available skills
--source DIR                                                override source skills directory
```

The installer validates every `SKILL.md` frontmatter (`name` matches folder,
non-empty description, <=1024 chars) and refuses to overwrite existing skills
without `--force`. It copies only skill directories (plus their scripts,
references, assets, licenses).

### Claude Code plugin

The repository root is also a Claude Code plugin (`.claude-plugin/plugin.json`
with `skills/` at the root):

```bash
claude --plugin-dir .
# or validate:
claude plugin validate .
```

Plugin skills are namespaced (for example `/multi-agent-coder:multi-agent-coder`);
project or user installs expose them without the plugin prefix.

### Agents without native skill discovery

Point the agent's `AGENTS.md`, `CLAUDE.md`, or rules file at
`skills/multi-agent-coder/SKILL.md` and tell it to follow the referenced skill
files in `skills/<name>/SKILL.md`. Any agent with filesystem and shell access
can run the toolkit scripts directly with `python skills/agentic-delivery-toolkit/scripts/...`.

## How an end-to-end run works

Once installed, ask the agent to build a product, for example:

> Build a CLI todo app with SQLite persistence, tests, README, and Dockerfile.
> First find and document a sample dataset for seed tasks, then specify, implement,
> verify with the deterministic gates and sandbox, and deliver a report.

The orchestrator skill (`multi-agent-coder`) walks through the same phases as
the repository graph:

1. **Discover data** - `discover-data-sources` + `profile_data.py` -> `DATA_SOURCES.md`
2. **Spec and plan** - `spec-and-plan` + `planner_prompt.txt` -> `SPEC.md`, `manifest.json`
3. **Implement** - `implement-incrementally` + `coder_prompt.txt` + `skill_guidance.py --node coder` + `--api-summary`
4. **Review** - `review-and-harden` + `reviewer_prompt.txt` + `check_gates.py` / `check_coherence.py`
5. **Verify and repair** - `verify-and-repair` + `tester_prompt.txt` + `generate_acceptance.py`, `validate_delivery.py`, `run_sandbox.py`, `repair_queue.py`
6. **Deliver** - `deliver-result` + final `validate_delivery.py` -> `REPORT.md`

Quick manual check (from any project directory, with `<toolkit>` resolved to the
installed toolkit skill directory):

```bash
# deterministic guidance for a step
python <toolkit>/scripts/skill_guidance.py --node planner --task "Build a FastAPI app" --render

# static preflight + repair queue, no Docker
python <toolkit>/scripts/validate_delivery.py --project . \
  --task "Build a FastAPI app with tests and README" --manifest manifest.json --json

# CLI acceptance tests from the spec + full validation in Docker
python <toolkit>/scripts/generate_acceptance.py --project . \
  --task "Build a CLI todo app. Commands: add <title>, list, done <id>, remove <id>" --json
python <toolkit>/scripts/validate_delivery.py --project . \
  --task "Build a CLI todo app with tests. Commands: add <title>, list, done <id>" \
  --generate-acceptance --run-tests --json
```

Exit codes: `0` pass, `1` issues/tests failed, `2` usage error or environment
blocker (for example Docker unavailable). Every tool supports `--json`.

## Safety contract

- **Read-only acceptance tests**: `tests/test_acceptance_spec.py` is generated
  deterministically and must never be edited to pass; fix the application.
- **Fail closed**: missing Docker, an unavailable reviewer, or a failing gate
  is not a pass.
- **No host execution of untrusted code**: `run_sandbox.py` refuses to fall
  back to the host and runs as the invoking uid/gid with dropped capabilities,
  read-only root, optional offline tests, and resource limits.
- **No weakened checks**: never delete/skip tests, add `|| true`, ignore lint,
  or lower constraints to get green.
- **No secrets in tracked files**: environment variable names go in
  `.env.example`; `.env` stays untracked.
- **Data provenance**: never fabricate sources, licenses, samples, or API
  behavior.

## Provenance and maintenance

- The 10 engineering cards are distilled from the Addy Osmani agent-skills
  project at commit `301b02b12bff98e4688e6984af6556802322bbde` (MIT). See
  `skills/UPSTREAM.md` and the `LICENSE-agent-skills.txt` files in the relevant
  skill directories.
- The upstream vendored snapshot under `app/skills/vendored/` remains
  provenance only; no upstream hook or script is executed.
- Prompt assets and cards are synced with `app/agents/prompts.py` and
  `app/skills/cards/`; `tests/test_skills_package.py` enforces the match and
  tests every script, installer target, and isolation flag. If you change the
  runtime prompts/cards/tools, update the packaged copies and rerun:

```bash
uv run pytest tests/test_skills_package.py
uv run ruff check app tests skills scripts
uv run ruff format --check app tests skills scripts
```

## Packaging for a skill marketplace

Build the upload archive with the deterministic packager:

```bash
python scripts/package_skills.py
python scripts/package_skills.py --check --json
```

The output is `dist/multi-agent-coder-skills.zip`, containing only the clean
`skills/` tree with sorted entries, fixed timestamps, normalized non-executable
modes, and no caches, secrets, hidden files, symlinks, or bundled dependencies.
Every script stays below 20 KB and runs standalone from a temporary file without
reading sibling package files. The upstream MIT attribution and license text
travel inside the ZIP as `skills/UPSTREAM.md`,
`skills/LICENSE-addyosmani-agent-skills`, and
`skills/agentic-delivery-toolkit/UPSTREAM.md` with its license copy. Listing copy
and the 512 x 512 logo live in `agensi/listing.md` and `agensi/logo.png`.
