# Tool reference

All scripts accept `--project` (or `--source` for `profile_data.py`), print
human-readable output by default, and support `--json` for machine-readable
output. Errors go to stderr with exit code 2.

## `skill_guidance.py`

Flags: `--node planner|coder|reviewer|tester`, `--task`, `--file`, `--repairing`,
`--max-chars` (default 2000), `--card-chars` (default 700), `--render`,
`--ids-only`, `--list`, `--json`.

JSON shape: `{"skills": [...], "guidance": "..."}`.

## `check_coherence.py`

Flags: `--project`, `--file`, `--strict`, `--api-summary`, `--json`.

JSON shape: `{"passed": bool, "issues": [{file, message, related}], "repair_queue": [{path, purpose}]}`.

Checks: imports of missing names/modules, attribute access on imported modules,
call arity/keyword checks against real signatures, `mock.patch`/`patch.object`
targets, undefined globals (via `symtable`), test design (no tests, no asserts,
constant-only asserts, no project import), and syntax errors.

## `check_gates.py`

Flags: `--project`, `--task`, `--manifest FILE`, `--security-only`,
`--dod-only`, `--json`.

JSON shape: `{"passed": bool, "issues": [{file, message, related}], "repair_queue": [{path, purpose}]}`.

Security rules: dynamic code execution, direct OS command invocation, shell subprocesses,
async shell subprocess helpers, `pickle`/`marshal` loads, unsafe YAML loads,
`verify=False`, `tempfile.mktemp`, and hardcoded secret-like string constants.

Definition of done: model tests exist when requested, README exists with enough
content and documents CLI commands, Dockerfile exists when requested, declared
dependency file exists, no `TODO`/`FIXME` comments, runnable entry point exists.

## `generate_acceptance.py`

Flags: `--project`, `--task`, `--output`, `--timeout` (default 30), `--dry-run`,
`--json`.

Triggers only for CLI tasks mentioning cli/argparse/command-line and documenting
at least two commands plus a known entry module (`src/main.py`, `main.py`,
`src/cli.py`, `cli.py`, `src/__main__.py`, `app/main.py`). Writes
`tests/test_acceptance_spec.py`; returned result marks it `read_only: true`.

## `repair_queue.py`

Flags: `--project`, `--logs FILE` or `--log-text TEXT`, `--json`.

JSON shape: `{"repair_queue": [{path, purpose}]}`.

Maps pip resolution failures and missing third-party modules to
`requirements.txt`, traceback/import failures to culprit files, acceptance-test
failures to the entry point, and defaults to app code repair. Also exposes
`sanitize_run_command()` and `normalize_requirements()` for scripting.

## `run_sandbox.py`

Flags: `--project`, `--command` (default `pytest -v`), `--timeout` (default 300),
`--image` (default `agent-sandbox:py3.11`), `--memory` (1g), `--cpus` (1.0),
`--pids-limit` (256), `--cache-dir` (`.sandbox-cache`), `--no-network-install`,
`--allow-network`, `--no-compile-gate`, `--user`, `--json`.

Container policy: `--network none` for test phase (bridge for dep install),
`--cap-drop ALL`, `no-new-privileges`, read-only root, 64MB noexec `/tmp`,
non-root user, pids/memory/CPU limits, writable `/ws` mount, `/deps` cache,
bytecode redirected to `/tmp`, cleanup of caches/db files. Falls back from the
sandbox image to `python:3.11-slim` with pytest installed only if the configured
image is absent. Fails closed when Docker is unavailable.

JSON shape: `{"exit_code": int, "success": bool, "unavailable": bool, "logs": str}`.

## `validate_delivery.py`

Flags: `--project`, `--task`, `--manifest FILE`, `--generate-acceptance`,
`--acceptance-timeout`, `--run-tests`, `--test-command`, `--sandbox-timeout`,
`--image`, `--cache-dir`, `--static-only`, `--json`.

Order: optional acceptance generation -> Python syntax -> coherence -> gates ->
merged repair queue -> optional sandbox test run (skipped if static checks
failed). JSON includes `passed`, `unavailable`, `syntax_issues`,
`coherence_issues`, `gate_issues`, `issues`, `repair_queue`, `acceptance`, and
`tests`.

## `profile_data.py` (discover-data-sources skill)

Flags: `--source PATH_OR_URL`, `--format`, `--sample`, `--max-rows` (10000),
`--timeout` (10s), `--delimiter`, `--json`.

JSON shape: `{"source", "name", "format", "bytes", "sha256_prefix", "rows",
"truncated", "columns": [{name, inferred_type, nulls, sample_values}], "sample"}`.
Bounded to 5 MB; remote reads time-limited.
