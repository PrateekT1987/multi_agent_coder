---
name: verify-and-repair
description: "Verify an agent-built project with syntax checks, test/source coherence, security and definition-of-done gates, deterministic CLI acceptance tests, and isolated Docker sandbox test runs, then map failures to exact repairs. Use after implementation, when tests fail or are missing, before declaring work done, or when asked to debug and repair a failing project."
license: MIT
version: 0.1.0
tags:
  - testing
  - debugging
  - verification
  - sandbox
  - acceptance-tests
use_cases:
  - Verify an agent-built project with static gates and tests
  - Generate deterministic CLI acceptance tests from a task spec
  - Run tests inside an isolated Docker sandbox
  - Map test failures to exact repair targets
---

# Verify and Repair

Prove the product works and repair root causes. Static checks run before the
sandbox so pointless container runs are skipped; generated acceptance tests are
read-only proof derived from the task spec.

## Verification procedure

1. **TDD and debugging cards.** Apply
   `references/test-driven-development.md` and
   `references/debugging-and-error-recovery.md`. Write/fix tests that assert
   outcomes (state, output, exit code), not internals.
2. **Project config.** Ensure pytest can import project modules, for example
   `pytest.ini` with `[pytest]\npythonpath = .\ntestpaths = tests`, or the
   equivalent `pyproject.toml` setting.
3. **Generate deterministic CLI acceptance tests** when the task describes a CLI
   with at least two commands and a known entry module:
   ```bash
   python <toolkit>/scripts/generate_acceptance.py --project . --task "<task>" --json
   ```
   This writes `tests/test_acceptance_spec.py` (read-only). Never edit it to
   pass; fix the CLI entry point. The suite checks `--help`, missing-argument
   exit codes, persistence, and documented add/list/done/remove behavior.
4. **Static pre-flight (skips sandbox on failure):**
   ```bash
   python <toolkit>/scripts/validate_delivery.py --project . --task "<task>" \
     --manifest manifest.json --json
   ```
   This runs syntax, test/source coherence, security, and definition-of-done
   gates and returns one merged `repair_queue`.
5. **Sandbox test run (only when static checks pass):**
   ```bash
   python <toolkit>/scripts/run_sandbox.py --project . --command "pytest -v" --json
   ```
   Or run it through `validate_delivery.py --run-tests --json`. The sandbox:
   installs dependencies in a separate networked phase into a per-project cache,
   runs tests offline by default as the invoking uid/gid with read-only root,
   dropped capabilities, pids/memory/CPU caps, compileall preflight, and cleanup.
   If Docker is unavailable it fails closed - never run untrusted generated code
   on the host.
6. **Repair loop.** On failure, map logs to repair targets:
   ```bash
   python <toolkit>/scripts/repair_queue.py --project . --logs logs.txt --json
   ```
   Fix the root cause (not symptoms), rerun the same checks plus neighboring
   tests, and restart at step 4. Default max attempts: 6. If the failure names
   `test_acceptance_spec`, repair the application entry point, never the test.
7. **Tester model pass (optional).** If generating missing unit tests, fill
   `assets/tester_prompt.txt` with `{files}`, `{task}`, `{skills}` or follow its
   rules directly.

## Failure routing

| Signal | Target |
| --- | --- |
| Coherence issue | Named test file, aligned to real source API |
| Security/DoD gate issue | Named file |
| Acceptance failure | Application entry point (`src/main.py` etc.) |
| Dependency resolution / missing third-party module | `requirements.txt` |
| Traceback in project file | That file |
| Docker unavailable | Report blocker; do not fall back to host |

## References

- `assets/tester_prompt.txt` - tester prompt template
- `references/test-driven-development.md`
- `references/debugging-and-error-recovery.md`
