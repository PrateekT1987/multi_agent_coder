# End-to-end workflow reference

This is the portable version of the `multi_agent_coder` graph:
Planner -> RAG/context -> Coder -> Reviewer -> Tester loop, plus data discovery
and delivery. It is a state machine you execute with normal coding tools.

## State and artifacts

Keep these artifacts in the project root so the work is reproducible:

| Artifact | Written by | Purpose |
| --- | --- | --- |
| `DATA_SOURCES.md` | `discover-data-sources` | Candidate and chosen sources, access, license, schema, sample, fallback |
| `SPEC.md` | `spec-and-plan` | Objective, scope, surface, data, success criteria, boundaries |
| `manifest.json` | `spec-and-plan` | Ordered `[{"path", "purpose"}]` file manifest |
| `tests/test_acceptance_spec.py` | `generate_acceptance.py` | Read-only deterministic CLI acceptance tests |
| `REPORT.md` | `deliver-result` | Commands, test results, data sources, limitations |

## Phase contract

### 0. Intake

- Capture the user-visible outcome in one sentence.
- Identify constraints: language/runtime, interface (CLI/API/library), storage,
  packaging (Docker/README), security, data licensing/privacy.
- If the task is ambiguous, choose the simplest defensible interpretation and
  write the assumption into `SPEC.md`; ask the user only when a wrong choice
  would be expensive or unsafe.

### 1. Discover data (optional but explicit)

- Enumerate what data the product needs: inputs, reference data, seed data,
  external APIs, persistence format.
- If no external data is needed, record `DATA_SOURCES.md` stating "none needed"
  and why.
- If data is needed, follow `discover-data-sources`: search/fetch live sources,
  verify availability, check license/terms, profile schema and sample rows with
  `profile_data.py`, and record a fallback for offline/failed access.
- Never fabricate a dataset URL, row content, license, or API response.

### 2. Spec and plan

- Write `SPEC.md` using the spec-driven card; keep it to one page.
- Write the plan as an ordered manifest and vertical slices. Include
  `requirements.txt`/`pyproject.toml`, tests, `README.md`, and `Dockerfile`
  when the task asks for them.
- Include the data source decision and its schema in the spec.

### 3. Implement

- For each manifest entry:
  1. `skill_guidance.py --node coder --task ... --file <path> --render`
  2. `check_coherence.py --project . --api-summary` to see the authoritative
     public API of already-written source modules.
  3. Fill the coder prompt at
     `implement-incrementally/assets/coder_prompt.txt` (substitute `{task}`,
     `{architecture}`, `{plan}`, `{file_path}`, `{purpose}`, `{api_summary}`,
     `{skills}`, `{existing_files}`, `{context}`), or write the file directly
     following the same rules.
  4. Validate Python syntax and imports before moving on.
- If a test file is requested, reference only names in the API summary with the
  exact parameters. Never invent constants, functions, attributes, or kwargs.

### 4. Review and harden

- For each file:
  1. Run static coherence (`check_test_file` via `check_coherence.py --file`
     for tests, or `check_source_file` logic for source) and security gate
     (`check_gates.py --project . --task ... --security-only --json`).
  2. If clean, fill the reviewer prompt at
     `review-and-harden/assets/reviewer_prompt.txt` or apply its five axes
     directly.
  3. A finding is `REVISE` with the file path and exact fix. Never approve with
     a known failing test, TODO, placeholder, or security issue.
- Reviewer unavailability or unparseable output fails closed.

### 5. Verify and repair

1. Ensure `pytest.ini` or `pyproject.toml` puts the project root on the Python
   path (for example `[pytest]\npythonpath = .`).
2. Generate deterministic acceptance tests for CLI specs:
   `generate_acceptance.py --project . --task "<task>" --json`.
3. Run static pre-flight:
   `validate_delivery.py --project . --task "<task>" --manifest manifest.json --json`.
   Static issues skip the sandbox and produce a repair queue.
4. If static checks pass, run the sandbox:
   `run_sandbox.py --project . --command "pytest -v" --json`, or use
   `validate_delivery.py ... --run-tests`.
5. On failure, map logs to files:
   `repair_queue.py --project . --logs <logfile> --json`.
   Repair the root cause and restart from step 3.
6. Stop after `MAX_ITERATIONS` (default 6) failed repair attempts and report the
   failing checks and logs instead of looping forever.

Failure routing rules:

| Failure | Repair target |
| --- | --- |
| Static coherence issue | The test file named in the issue, matching real source API |
| Security/DoD gate issue | The file named in the issue |
| `tests/test_acceptance_spec.py` fails | Application entry point (`src/main.py` or similar), never the acceptance test |
| Dependency resolution failure | `requirements.txt` |
| Traceback in project code | The file in the traceback |
| Missing third-party module | `requirements.txt` |
| Docker unavailable | Report blocker; do not fall back to host execution |

### 6. Deliver

- Run final `validate_delivery.py` with all enabled checks.
- Confirm `README.md` has install, run, test, env, data source, and command
  documentation; confirm `Dockerfile` is non-root and runnable when requested.
- Remove temporary files, caches, secrets, TODO/FIXME markers, and generated
  test artifacts; keep generated acceptance tests.
- Write `REPORT.md` with what was built, exact run/test commands, verification
  results, data sources/licensing, and known limitations.

## Graph mapping

| Original node | Portable phase | Deterministic helper |
| --- | --- | --- |
| Planner | `spec-and-plan` | `skill_guidance.py --node planner`, `planner_prompt.txt` |
| RAG/context | `discover-data-sources` | `profile_data.py`, `DATA_SOURCES.md` |
| Coder | `implement-incrementally` | `skill_guidance.py --node coder`, `check_coherence.py --api-summary`, `coder_prompt.txt` |
| Reviewer | `review-and-harden` | `check_gates.py`, `check_coherence.py`, `reviewer_prompt.txt` |
| Tester | `verify-and-repair` | `generate_acceptance.py`, `validate_delivery.py`, `run_sandbox.py`, `repair_queue.py`, `tester_prompt.txt` |
