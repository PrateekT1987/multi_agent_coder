---
name: spec-and-plan
description: "Write a one-page specification, constraints, and an ordered file manifest before coding. Use when starting a greenfield feature or product, when requirements are ambiguous, when asked to plan an implementation, or after data discovery to turn a task into a concrete, testable build plan."
license: MIT
version: 0.1.0
tags:
  - specification
  - planning
  - file-manifest
  - constraints
  - architecture
use_cases:
  - Turn an ambiguous task into a one-page SPEC.md
  - Create an ordered, justified implementation file manifest
  - Define CLI or API surfaces, success criteria, and boundaries
  - Plan vertical implementation slices before coding
---

# Spec and Plan

Convert the task and data decisions into a testable contract and an ordered,
justified file manifest. Do not write product code during this phase.

## Steps

1. **Draft `SPEC.md`** using `references/spec-template.md`:
   - Objective in one sentence.
   - In scope / explicitly out of scope.
   - Exact surface: commands, flags, endpoints, inputs, outputs, exit codes,
     error responses.
   - Data: chosen source(s), storage location/schema/file names.
   - Success criteria: conditions a stranger can check with commands.
   - Boundaries: always / ask first / never.
   - Constraints: runtime, dependencies, security, privacy, size limits, CI.
2. **Apply engineering cards.** Read `references/spec-driven-development.md`,
   `references/planning-and-task-breakdown.md`, and
   `references/constraint-driven-development.md`. Keep assumptions explicit.
3. **Build the file manifest.** Produce an ordered list of `{path, purpose}`
   files. Include runtime entry point, source modules, tests, dependency file,
   `README.md`, and `Dockerfile` when requested. Every file must be justified by
   the spec; merge tiny modules and keep files under ~300 lines.
4. **Slice vertically.** Order tasks so every step leaves a runnable, testable
   path (entry point + storage + one test) before polishing docs/packaging.
5. **Select planner guidance.** Use the deterministic router:
   ```bash
   python <toolkit>/scripts/skill_guidance.py --node planner --task "<task>" --render
   ```
   For a model-driven planning pass, fill
   `assets/planner_prompt.txt` with `{task}` and `{skills}`. Parse the JSON
   result into `architecture`, `plan`, `file_manifest`; save the plan as
   `manifest.json`.
6. **Check consistency.** Every success criterion must be testable; every
   manifest path must map to a criterion; every external dependency and data
   source must be declared. If the task asks for a CLI, document the exact
   commands now because deterministic acceptance tests are derived from them.

## Output

- `SPEC.md`
- `manifest.json` (list of `{"path": ..., "purpose": ...}`)
- Short assumptions/risks list

## References

- `assets/planner_prompt.txt` - planner prompt template ({task}, {skills})
- `references/spec-template.md`
- `references/spec-driven-development.md`
- `references/planning-and-task-breakdown.md`
- `references/constraint-driven-development.md`
