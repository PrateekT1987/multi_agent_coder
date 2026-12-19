---
name: multi-agent-coder
description: "End-to-end workflow for building and delivering agentic software products: discover and validate data sources, write a spec and file plan, implement in thin slices, review and harden, verify with deterministic gates and CLI acceptance tests in an isolated sandbox, repair root causes, and deliver a documented runnable result. Use when asked to build a new app, CLI, API, service, or agentic product from a task description, especially when the job includes finding data, generating code and tests, quality gates, or a final deliverable."
license: MIT
version: 0.1.0
tags:
  - agentic-coding
  - multi-agent
  - software-delivery
  - workflow-orchestration
  - quality-gates
use_cases:
  - Build a new app, CLI, API, or agentic product from a task description
  - Coordinate data discovery, planning, implementation, review, verification, and delivery
  - Run deterministic acceptance tests and isolated sandbox checks before shipping
  - Repair failing projects and prepare a documented final deliverable
---

# Multi-Agent Coder

Build a complete, runnable product from a task description by orchestrating a
small set of specialist skills and deterministic tools. Do not jump straight to
writing files: data decisions, the spec, the plan, review, and verification are
explicit phases with artifacts.

## Specialist skills in this suite

Load and follow the matching skill for each phase:

| Phase | Skill | Outcome |
| --- | --- | --- |
| 1. Find data | `discover-data-sources` | Chosen, licensed, profiled data source or an explicit "no external data" decision |
| 2. Specify & plan | `spec-and-plan` | One-page `SPEC.md`, constraints, ordered `file_manifest` |
| 3. Implement | `implement-incrementally` | Runnable slices written in manifest order |
| 4. Review & harden | `review-and-harden` | Exact `REVISE` findings and repair queue |
| 5. Verify & repair | `verify-and-repair` | Acceptance tests, static gates, sandbox pytest results |
| 6. Deliver | `deliver-result` | README, run instructions, final validation report |
| Tools | `agentic-delivery-toolkit` | Stdlib-only scripts for routing, gates, coherence, acceptance, sandbox, repair queue, data profiling |

All seven specialist skills ship in this pack. When your agent exposes skills by
name, load the matching skill; otherwise read the sibling `<name>/SKILL.md`
file from the pack. Each deterministic script is standalone, so it can be run
directly with Python without installing dependencies.

## Workflow

1. **Intake.** Restate the user-visible outcome, constraints, data needs, and
   definition of done. Ask only blocking questions; otherwise pick the simplest
   defensible reading and record the assumption.
2. **Discover data.** Follow `discover-data-sources`. Verify every source you
   name; never invent URLs, datasets, licenses, or API behavior. Profile local
   or remote data with `profile_data.py`. Write `DATA_SOURCES.md` (or state
   that no external data is needed).
3. **Spec and plan.** Follow `spec-and-plan`. Produce `SPEC.md` with objective,
   scope, exact CLI/API surface, data/storage, success criteria, boundaries, and
   constraints. Produce an ordered file manifest where every file is justified.
4. **Implement incrementally.** Follow `implement-incrementally`. For each file
   run `skill_guidance.py --node coder --task ... --file ... --render` and
   `check_coherence.py --api-summary` first. Write one thin complete slice at a
   time; no TODO markers, no invented APIs, no secrets.
5. **Review and harden.** Follow `review-and-harden`. Run `check_gates.py` and
   the test coherence check on each slice. A deterministic failure blocks
   acceptance; queue exact repairs by path.
6. **Verify and repair.** Follow `verify-and-repair`. Generate deterministic CLI
   acceptance tests from the task spec when applicable, run coherence and
   definition-of-done gates, then execute tests in the isolated Docker sandbox.
   Static failures skip the sandbox and go straight to the repair queue. Repair
   only the application, never generated acceptance tests.
7. **Deliver.** Follow `deliver-result`. Run the final `validate_delivery.py`
   check, confirm README/Dockerfile/dependencies/entry point, remove TODOs and
   secrets, and report what was built, how to run it, which data sources were
   used, and any remaining limitation.

## Non-negotiable rules

- **Read-only acceptance tests.** Never edit `tests/test_acceptance_spec.py` to
  make it pass; fix the application.
- **Fail closed.** If the reviewer, a gate, or the sandbox is unavailable, do
  not call the work done.
- **No host execution of untrusted code.** Use `run_sandbox.py`; if Docker is
  unavailable, report the blocker instead of running generated code locally.
- **No weakened checks.** Never delete/skip tests, add `|| true`, ignore lint, or
  lower constraints to get green.
- **No secrets in files.** Read secrets from the environment and document their
  names in `.env.example`; never commit `.env`.
- **Data provenance is part of the product.** Record source, access method,
  license/terms, retrieval date, schema, sample, freshness, and fallback.

## Quick tool examples

Resolve `<toolkit>` to the installed `agentic-delivery-toolkit` skill directory.

```bash
python <toolkit>/scripts/skill_guidance.py --node planner --task "..." --render
python <toolkit>/scripts/skill_guidance.py --node coder --task "..." --file src/main.py --render
python <toolkit>/scripts/check_coherence.py --project . --api-summary
python <toolkit>/scripts/check_gates.py --project . --task "..." --manifest manifest.json --json
python <toolkit>/scripts/generate_acceptance.py --project . --task "..." --json
python <toolkit>/scripts/validate_delivery.py --project . --task "..." --manifest manifest.json \
  --generate-acceptance --run-tests --json
```

See `references/workflow.md` for the detailed phase/state contract and
`references/skill-routing.md` for routing rules. Keep `SPEC.md`, `DATA_SOURCES.md`,
`manifest.json`, and the repair queue in the project so every decision is
auditable.
