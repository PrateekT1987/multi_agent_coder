---
name: deliver-result
description: "Prepare and verify the final deliverable of an agent-built product: README with real commands, Dockerfile when needed, dependency declarations, entry point, .env.example without secrets, CI guidance, and a delivery report. Use when implementation passes tests, when asked to package or hand off a result, or before committing/pushing the finished product."
license: MIT
version: 0.1.0
tags:
  - delivery
  - documentation
  - docker
  - ci-cd
  - handoff
use_cases:
  - Package a verified product for handoff or deployment
  - Write a README, delivery report, and project checklist
  - Verify .env.example, Dockerfile, dependencies, and entry points
  - Run final definition-of-done checks before release
---

# Deliver Result

Package the verified product so another person can install, run, test, and
understand it. Delivery is only complete after the final deterministic
validation passes.

## Checklist

1. **Run final validation.**
   ```bash
   python <toolkit>/scripts/validate_delivery.py --project . --task "<task>" \
     --manifest manifest.json --generate-acceptance --run-tests --json
   ```
   Require `"passed": true`; if anything fails, return to `verify-and-repair`.
2. **Required files by task:**
   - Entry point (`src/main.py`, `main.py`, or framework app) runnable from docs
   - `requirements.txt` or `pyproject.toml` with real pinned/lower-bounded deps
   - Project tests (including untouched generated `tests/test_acceptance_spec.py`)
   - `README.md` with install, run, test, env, data source, and exact documented
     commands
   - `Dockerfile` when requested: runnable and non-root (create/use a non-root
     user, no secrets baked in)
   - `.env.example` when env vars are needed; `.env` stays untracked
   - `DATA_SOURCES.md` and `SPEC.md` when applicable
3. **Hygiene.**
   - No `TODO`/`FIXME`, debug prints, caches, generated databases, or `.env`.
   - No secrets or tokens in tracked files; env var names only in docs.
   - No `|| true`, skipped tests, disabled lint rules, or weakened assertions.
   - Apply `references/ci-cd-and-automation.md` when adding CI.
4. **Write `REPORT.md`** using `references/delivery-report-template.md`:
   built outcome, exact run/test commands, final validation result, data
   sources/licensing, known limitations, and review notes.
5. **Commit/push only when asked or when the workflow requires it.** Never commit
   `Misc/`, `.env`, secrets, or generated workspace/cache artifacts.

## Quality bar

Use `references/definition-of-done.md` as the final checklist. If a constraint
cannot be met, state it clearly in the report; do not silently drop it.

## References

- `references/definition-of-done.md`
- `references/ci-cd-and-automation.md`
- `references/delivery-report-template.md`
