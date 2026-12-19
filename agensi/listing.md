# Agensi listing copy

Asset: `agensi/logo.png` is a 512 x 512 PNG logo (under 5 MB). Upload the clean
package produced by `scripts/package_skills.py`. The ZIP contains only the
`skills/` tree and eight intended skills; do not upload the repository root,
which also contains vendored card skills under `app/skills/vendored/` and
application code. Caches, secrets, hidden files, symlinks, and executables are
excluded or rejected.

## Listing fields

### Name

Multi-Agent Coder: Spec-to-Delivery Builder

### Summary

Guide an AI coding agent from a rough product request to a tested, documented,
runnable delivery using data discovery, specs, deterministic quality gates,
acceptance tests, and an isolated Docker sandbox.

### What it does

- Turns a rough product request into a spec, ordered file manifest, and runnable vertical slices
- Finds, verifies, profiles, and documents data sources before code is written
- Checks tests against real source APIs and blocks security and definition-of-done defects
- Generates deterministic CLI acceptance tests from the documented command surface
- Runs project tests in a locked-down offline Docker sandbox and maps failures to exact files
- Packages a verified result with a README, dependency file, Dockerfile, and delivery report

### Who it's for

| Who | What they get | A request to try |
| --- | --- | --- |
| Solo developers building a new app, CLI, API, or agentic tool | A repeatable build-verify-deliver workflow that does not stop at the first plausible code dump | "Build a CLI todo app with add, list, done, and remove commands, tests, a README, and a Dockerfile." |
| Product engineers extending an existing codebase | Incremental slices constrained by the real public API, with deterministic checks before merge | "Add a paginated search endpoint to this service without breaking existing tests." |
| Data-minded builders who need trustworthy inputs | Source candidates verified for access, license, schema, nulls, and fallback before planning | "Find and profile a public dataset for monthly transit ridership, or tell me if no external data is needed." |
| Platform and developer-experience teams | A reusable skill pack with standalone stdlib scripts that install into any agent that discovers SKILL.md folders | "Review this generated project, run the gates, and repair failures in the sandbox." |

## About this skill

### The problem

Asking an AI agent to build a whole product often produces a fast first draft
with missing data decisions, invented APIs, shallow tests, skipped security
checks, or no way to run the result. Long prompts help, but they drift between
steps and are hard to audit. Multi-Agent Coder turns that loose prompt into a
small, explicit delivery pipeline with artifacts and deterministic checks at
every phase.

### How it works

The pack contains eight coordinated skills. The main `multi-agent-coder` skill
walks through six phases and hands off to a specialist skill for each one:

1. **Discover data.** Find candidate sources, verify access and licensing, and
   profile CSV, TSV, JSON, JSONL, or text data with a bounded standalone
   profiler. Write `DATA_SOURCES.md`, or record that no external data is needed.
2. **Specify and plan.** Produce a one-page `SPEC.md` and an ordered
   `manifest.json` with exact commands, endpoints, success criteria, and
   constraints before writing product code.
3. **Implement incrementally.** Build thin runnable slices in manifest order,
   guided by routing cards and the real source API summary, without state
   shortcuts, placeholders, or invented interfaces.
4. **Review and harden.** Run deterministic security and definition-of-done
   gates plus test/source coherence checks, returning exact findings and a
   repair queue by file path.
5. **Verify and repair.** Generate read-only CLI acceptance tests from the
   documented commands, run static preflight checks, then execute tests inside
   an isolated Docker container. Failures map to the files that need repair.
6. **Deliver.** Confirm the README, dependency declaration, entry point,
   `.env.example`, and optional Dockerfile, then run one final validation command
   and report how to run and verify the result.

The `agentic-delivery-toolkit` skill exposes the scripts directly:
`skill_guidance.py`, `check_coherence.py`, `check_gates.py`,
`generate_acceptance.py`, `repair_queue.py`, `run_sandbox.py`,
`validate_delivery.py`, and the data profiler `profile_data.py`. Each script is
a self-contained Python file under 20 KB that runs from a temporary file, so it
can be used without installing the rest of the pack.

### Frameworks and tools

The scripts use only the Python standard library. Sandboxed tests require the
Docker CLI and a reachable daemon; no model API, account, or hosted service is
required. The skills are plain Markdown instruction files plus prompt templates,
engineering cards, and reference checklists, so they work with any agent that
loads SKILL.md folders and can run Python.

### Why this beats prompting it yourself

A single prompt can describe good engineering habits, but it rarely enforces
them. This pack makes the important steps mechanical: it refuses contradictory
test/source imports, flags hardcoded secrets and unsafe command execution,
requires README commands and tests when the task asks for them, derives CLI
acceptance tests from the spec instead of trusting the model to remember them,
and runs generated code only inside a restricted container. The output includes
audit artifacts such as `SPEC.md`, `manifest.json`, `DATA_SOURCES.md`, and a
repair queue instead of a chat response you have to reconstruct later.

### Use cases

- Build a greenfield CLI, API, service, or agentic tool from a task brief.
- Turn an ambiguous request into a spec and file plan before coding.
- Review generated code for security, coherence, and delivery gaps.
- Repair a failing project from test logs and a deterministic repair queue.
- Profile and document a dataset or remote data source before choosing it.
- Standardize how a team's agent plans, tests, and packages product work.

### Known limitations

- The deterministic checks are static heuristics and sandbox results, not a
  replacement for human security review or product judgment.
- Automatic acceptance-test generation applies to CLI tasks that document at
  least two commands and use a recognized entry module.
- Sandboxed verification requires Docker. The tools fail closed if Docker is
  unavailable rather than running untrusted project code on the host.
- The data profiler verifies reachability, format, schema, and bounded samples;
  it does not grant or guarantee license rights for a dataset.
- The scripts do not call a language model. They guide and check whichever agent
  is running the skill.

## Technical details

- **Skills included:** `multi-agent-coder`, `discover-data-sources`,
  `spec-and-plan`, `implement-incrementally`, `review-and-harden`,
  `verify-and-repair`, `deliver-result`, and `agentic-delivery-toolkit`.
- **Runtime:** Python 3.10 or newer. Scripts are standalone and standard
  library only. `pytest` is used in the target project or installed inside the
  sandbox container; it is not a dependency of the skill scripts.
- **Required service for sandboxed tests:** Docker CLI and a reachable daemon
  for `run_sandbox.py` and `validate_delivery.py --run-tests`. The tools try
  the configured sandbox image and fall back to the official Python 3.11 slim
  image only when needed. Static checks and local data profiling do not require
  Docker.
- **Artifacts written in the user's project when the workflow runs:**
  `SPEC.md`, `manifest.json`, `DATA_SOURCES.md`, `tests/test_acceptance_spec.py`,
  `README.md`, `Dockerfile`, `REPORT.md`, and `.env.example` as applicable.
- **Script outputs:** human-readable text by default and JSON with `--json`.
- **Exit codes:** `0` passed or succeeded, `1` issues found or tests failed, `2`
  usage error or environment blocker such as missing Docker.
- **Packaging:** the upload ZIP contains only the `skills/` tree with fixed
  timestamps, sorted entries, normalized non-executable file modes, and no
  caches, secrets, hidden files, or bundled dependencies.

## See it in action

**Request:** "Build a CLI todo app called Tasklog that stores tasks in
`tasks.json`. Commands: `add <title>`, `list`, `done <id>`, `remove <id>`.
Include tests, a README, a requirements file, and a Dockerfile."

**Result:**

1. The agent confirms no external dataset is required and records that decision
   in `DATA_SOURCES.md`.
2. It writes a one-page `SPEC.md` and a `manifest.json` covering the entry
   point, tests, README, requirements, Dockerfile, and pytest configuration.
3. Before writing the entry module, it asks `skill_guidance.py` for the coder
   phase guidance for `src/main.py` and reads the existing public API with
   `check_coherence.py --api-summary`.
4. It implements `src/main.py` in one runnable slice and adds
   `tests/test_main.py`. `check_coherence.py` and `check_gates.py` report no
   static issues, so the repair queue is empty.
5. `generate_acceptance.py` parses the documented commands and writes the
   read-only `tests/test_acceptance_spec.py` suite. The agent does not edit that
   file.
6. The final command runs acceptance generation, static checks, and the sandbox
   in one pass:

   ```bash
   python validate_delivery.py --project . --task "<task>" \
     --generate-acceptance --run-tests --json
   ```

7. The JSON result reports `"passed": true`, `"unavailable": false`, no
   coherence or gate issues, and an empty `repair_queue`. The sandbox installs
   test dependencies in a separate networked phase, runs the tests offline as
   the invoking user with dropped capabilities and a read-only root filesystem,
   and reports success with the log line `5 passed in 0.68s`.
8. The agent finishes with a delivery report listing the exact run and test
   commands, the files created, the verified Docker policy, and any remaining
   limitation. The application was never executed directly on the host.

## Compatibility note

Requires Docker. Docker is used for sandboxed test runs; all static checks,
guidance, acceptance generation, repair routing, and local data profiling work
without it. Requires Python 3.10 or newer. No third-party Python packages, API
keys, or external accounts are needed. The skills follow the SKILL.md folder
format used by Claude Code, Cursor, Copilot, Codex, OpenCode, and other agents
that discover `.agents/skills` or a skills directory.

## Pricing

Free

## Categories

1. Agents & Orchestration
2. Code Quality & Review
3. Testing & Debugging

## Tags and use cases

**Tags:** agentic-coding, multi-agent, software-delivery, workflow-orchestration,
quality-gates, static-analysis, acceptance-testing, docker-sandbox,
data-profiling, code-review

**Use cases:**

- Build a new app, CLI, API, or agentic product from a task description
- Coordinate data discovery, planning, implementation, review, verification, and delivery
- Run deterministic acceptance tests and isolated sandbox checks before shipping
- Repair failing projects and prepare a documented final deliverable
- Find and profile datasets or APIs with a written provenance record
- Review generated code for security, coherence, and definition-of-done defects

## Permissions review

The upload scan detects permissions from the ZIP. Review and confirm these:

- **Terminal and shell:** The agent runs the shipped Python scripts with the
  Python interpreter. `run_sandbox.py` and `validate_delivery.py --run-tests`
  invoke the Docker CLI using argument lists, not host shell interpolation.
  Inside the container, the requested test command runs through the container's
  shell after the container policy is applied. The sandbox cleanup uses targeted
  `find ... -delete` commands inside the throwaway container; no `rm -rf`
  command is used by the shipped skills.
- **Reads files:** The scripts read project files under the explicit `--project`
  directory, a manifest or log file passed by path, and the local source path
  passed to `profile_data.py`. `check_gates.py`, `check_coherence.py`,
  `generate_acceptance.py`, and `validate_delivery.py` scan project source and
  test files; the profiler reads the single `--source` file or URL.
- **Writes files:** `generate_acceptance.py` writes only
  `tests/test_acceptance_spec.py` inside the project (unless `--output` is
  supplied). Other scripts do not modify project files. The sandbox cleanup
  removes bytecode, pytest cache, coverage, and small database artifacts from
  the mounted workspace after the test run. Sandbox dependency caches are
  written under `.sandbox-cache` (or `--cache-dir`).
- **Network access:** `profile_data.py` can fetch a bounded, time-limited
  HTTP/HTTPS resource when the user explicitly supplies a URL; local file
  profiling makes no network call. `run_sandbox.py` and
  `validate_delivery.py --run-tests` use network access only for a separate
  dependency-install phase inside a container (disable with
  `--no-network-install`). The test phase runs offline by default and requires
  `--allow-network` to enable networking. No telemetry, analytics, or remote
  code downloads are performed by the skill scripts.
- **Environment variables and secrets:** No API keys, tokens, or accounts are
  required. The scripts do not harvest environment variables or send local data
  over the network. They read only the process user and group ids to run
  sandbox containers as a non-root user.
- **Services:** Docker is a required service for sandboxed test runs. Python
  3.10 or newer is the local runtime for all scripts. Docker is used only by
  `run_sandbox.py` and `validate_delivery.py --run-tests`; static workflows do
  not connect to external services. No login or Agensi tool is required.

## Limitations and FAQ

**Does the pack replace my coding agent?** No. It supplies the workflow,
references, prompts, and deterministic checks that the agent runs. Any model
that can read SKILL.md files and execute Python can use it.

**Does it run generated code on my machine?** No. `run_sandbox.py` and
`validate_delivery.py --run-tests` execute project tests inside a Docker
container. If Docker is unavailable they stop with an environment blocker and
exit code 2 instead of falling back to the host.

**What if I do not have Docker?** Static guidance, coherence checks, security
gates, definition-of-done checks, acceptance-test generation, repair routing,
and local data profiling still work. Only the sandbox test run is unavailable.

**Does it send my code or data anywhere?** The skill scripts contain no
telemetry. Network access happens only when you point `profile_data.py` at a URL
or when a sandbox dependency-install phase is enabled.

**Can I use it on an existing project?** Yes. The coherence, security, gate,
and repair tools accept any project directory and report issues by file path.
The full workflow is most prescriptive for new projects but the skills can be
loaded individually.

**Why are some files generated and marked read-only?** The acceptance suite is
derived from the task's documented commands so an agent cannot weaken it to get
a pass. When it fails, repair the application entry point rather than editing
the generated test.

**Does it support languages other than Python?** The deterministic scripts
currently analyze Python syntax, AST security rules, and Python test/source
coherence. The planning, specification, data discovery, review, and delivery
skills are language-neutral.

**Support:** Use the support contact on this Agensi listing. No outside
accounts, keys, or sign-ups are required.
