# Multi-Agent AI Coder - Greenfield Optimized
Production-ready multi-agent system using LangGraph + FastAPI + Docker sandbox, with pluggable LLMs (local Ollama `your preference` or any compatible hosted model).

## Architecture for Greenfield
Optimized for new projects: Planner -> RAG -> Coder -> Reviewer -> Tester loop.
- **No legacy context bloat** - RAG is optional, defaults to best-practice scaffolding
- **JSON-mode for 3B model** - mitigates weak tool-calling
- **Sandboxed execution** - every `pytest` run happens in an ephemeral Docker container, no host pollution
- **Self-repair loop** - test failures are mapped to concrete files (requirements/tests/src) and re-coded
- **Test/source coherence** - the coder and reviewer see the real public API of the source modules, and
  deterministic AST checks (undefined names, missing imports/attributes, call arity, `mock.patch` targets)
  reject contradictory tests before a sandbox run, so repairs get exact messages instead of a traceback
- **Deterministic acceptance tests** - for CLI specs the orchestrator parses the documented commands
  and writes `tests/test_acceptance_spec.py` itself: it drives the real entry point
  (`python -m src.main`) in a temp dir and checks `--help`, missing-argument exit codes, persistence
  and the add/list/done/remove lifecycle. The file is read-only - a failure always targets the app
- **Test design gate** - tests that define no `test_*`, assert nothing, only assert constants, or never
  import the project are rejected before the sandbox
- **Engineering skills** - distilled cards from `addyosmani/agent-skills` (spec, planning, constraints,
  incremental delivery, API design, TDD, review, security, debugging, CI) are routed deterministically
  per node and file, then rendered into the prompt within a hard character budget
- **Static quality gates** - a deterministic security pass (`eval`/`exec`, shell execution, unsafe
  deserialization, unsafe YAML, disabled TLS, hardcoded secrets) and a definition-of-done pass
  (tests, README/commands, Dockerfile, dependencies, entry point, no TODO markers) queue exact repairs
- **Observable** - streamed SSE events per node (planner, coder, reviewer, tester), structured JSON logs, request/run correlation IDs and Prometheus **`/metrics`**
- **Durable runs** - persistent SQLite job queue, per-node LangGraph checkpoints, queue/status/cancel endpoints; runs survive API restarts and resume from the last completed node

## Quick Start (docker compose)
```bash
# set your API_KEYS
docker compose up -d --build
# Sandbox image used to run generated tests (built on the host, used via the socket)
./scripts/build_sandbox.sh
# Pull models (first time ~2GB)
docker exec -it $(docker compose ps -q ollama) ollama pull "your preference"
docker exec -it $(docker compose ps -q ollama) ollama pull "your preference"

# API
curl http://localhost:8000/health

# Create greenfield project
curl -X POST http://localhost:8000/run \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $API_KEY" \
  -d '{"task": "Build a FastAPI URL shortener with SQLite, with tests and Dockerfile", "project_name": "url-shortener"}'
```

## Quick Start (local dev, uses host Ollama)
```bash
uv sync
./scripts/build_sandbox.sh          # sandbox image with pytest+FastAPI preinstalled
uv run uvicorn app.api.main:app --host 127.0.0.1 --port 8000
```

## LLM provider (Set your own LLM Provider)
`LLM_PROVIDER` selects the chat backend (embeddings can use local Ollama + `nomic-embed-text`):

- `ollama` (default): local `OLLAMA_MODEL` (`your preference`). Fully offline; slow on CPU (~1.5-3 tok/s).
- `compatible hosted model`
  

```bash
echo 'LLM_PROVIDER="your preference"
OPENROUTER_API_KEY=sk-or-...
OPENROUTER_MODEL="your preference"
```

See `.env.example` for all knobs (`MAX_ITERATIONS`, `FILE_REVISE_LIMIT`, `LLM_REQUEST_TIMEOUT`, ...).

## Engineering skills and static gates
The pipeline vendors 10 engineering skills from
[`addyosmani/agent-skills`](https://github.com/addyosmani/agent-skills) at a pinned commit
(see `app/skills/vendored/UPSTREAM.md`, MIT licence kept alongside). The full `SKILL.md`
files are provenance only; runtime loads the compact cards in `app/skills/cards/`.

- `app/skills/router.py` maps `(node, task, file path, repairing)` to skill ids with a pure
  function - no model chooses a skill and no upstream hook is executed.
- `app/skills/registry.py` renders selected cards into `{skills}` placeholders in the planner,
  coder, reviewer and tester prompts. `SKILLS_MAX_CHARS` caps the total and
  `SKILLS_CARD_CHARS` caps each card; `SKILLS_ENABLED=false` disables the feature.
- `app/tools/gates.py` runs a security AST pass and a definition-of-done pass before the
  sandbox. Findings name the file and the fix, queue that file for repair, and never touch
  the read-only acceptance tests. `STATIC_GATES=false` disables the pass.

```bash
SKILLS_ENABLED=true
SKILLS_MAX_CHARS=2000
SKILLS_CARD_CHARS=700
STATIC_GATES=true
```

Regeneration is explicit: re-vendor the pinned files, rebuild the cards, then run
`pytest tests/test_skills.py tests/test_gates.py`. The vendored tree is never imported.

## Installable agent skills (Claude Code, Cursor, Copilot, others)
The same skills, prompts, workflows, and deterministic tools are packaged as
portable Agent Skills under `skills/`, covering the end-to-end job from data
discovery through delivery. Install them into any agent's native skill folder:

```bash
python scripts/install_skills.py --agent claude --scope user
python scripts/install_skills.py --agent cursor --scope project --project /path/to/repo
python scripts/install_skills.py --agent copilot --scope project --project /path/to/repo
python scripts/install_skills.py --agent generic --scope user
```

The repository root is also a Claude Code plugin (`claude --plugin-dir .`).
The suite includes `multi-agent-coder` (orchestrator), `discover-data-sources`,
`spec-and-plan`, `implement-incrementally`, `review-and-harden`,
`verify-and-repair`, `deliver-result`, and `agentic-delivery-toolkit` (stdlib-only
scripts for routing, coherence, security/DoD gates, CLI acceptance tests,
repair queues, data profiling, Docker sandbox runs, and unified validation).
See [SKILLS.md](SKILLS.md) for the full installation matrix, workflow, tool
reference, and safety contract.

## API
All endpoints except `/health` and `/metrics` require the `X-API-Key` header (keys from
`API_KEYS`). Without configured keys the run endpoints return `503` (secure by default).

- `POST /run` - enqueue a run and stream events (planner, coder, reviewer, tester); always
  ends with a `done` event carrying `status` (`done` / `failed` / `cancelled` / `timeout` /
  `error`) and `tests_passed`; failures emit an `error` event first. Returns `X-Run-Id`.
- `POST /run/sync` - enqueue a run, wait for completion and return final state (`run_id`,
  `status`, `tests_passed`, logs); `504` on wall-clock timeout, `409` if cancelled.
- `GET /runs` - list runs (optional `?status=&limit=`)
- `GET /runs/{run_id}` - run status, result and stored events
- `POST /runs/{run_id}/cancel` - persist a cancel request (queued runs cancel immediately;
  running runs stop cooperatively at the next node boundary/poll and stay cancelled across
  restarts)
- `GET /projects` - list workspace projects
- `GET /projects/{name}` - list files in a project (`404` if missing)
- `GET /health` - public liveness probe (no secrets, no host paths)
- `GET /metrics` - Prometheus text-format metrics (protect at the ingress/network layer)

Admission control: `RATE_LIMIT_PER_MINUTE` per key, `MAX_CONCURRENT_RUNS` in-flight
runs (`429` + `Retry-After`), `RUN_TIMEOUT` whole-run wall clock (`504` / SSE `error`),
and request caps (task <= 4000 chars, project names `[A-Za-z0-9_-]{1,64}`).

Every request accepts/returns an `X-Request-ID` (generated when absent) and logs carry
`request_id` and `run_id`. JSON logs never include API keys, task text or file contents.

## Durable runs and cancellation
Runs are persisted in SQLite (`RUN_DB_PATH`) with events and status; LangGraph checkpoints
are stored in `CHECKPOINT_DB_PATH` using a stdlib `sqlite3` checkpointer (`app/runs/`).
A background dispatcher claims queued runs up to `MAX_CONCURRENT_RUNS`. On startup,
`running` rows left by a dead process are requeued and resume from their last completed
node; rows with a persisted cancel request recover as `cancelled`. SQLite WAL mode keeps
submission, progress and cancellation safe across API restarts. This is a single-replica
deployment model; use a shared queue/checkpointer (Postgres/Redis) before horizontal scale.

```bash
curl -N -X POST http://127.0.0.1:8000/run \
  -H 'Content-Type: application/json' \
  -H "X-API-Key: $API_KEY" \
  -d '{"project_name":"demo","task":"Build a CLI todo app with pytest tests"}'
```

## Workspace
All generated code goes to `workspace/<project_name>/`

## Sandbox isolation
Generated code is untrusted and only ever runs inside a throwaway container:

- **No host fallback** - if the Docker daemon is unreachable the run fails
  (`unavailable` in `/health`, `status: failed` on the run) instead of executing locally.
- **Non-root** - containers run as the invoking uid/gid (never root), so generated
  files and caches stay owned by you.
- **No network** during the test phase. `requirements.txt` is installed in a separate,
  explicitly networked phase into `.sandbox-cache/<project>/deps`, keyed by a hash of
  the effective requirements, so unchanged projects never rerun pip.
- **Bounded** - `--cap-drop ALL`, `no-new-privileges`, read-only root filesystem with a
  64 MB `/tmp` tmpfs, pids limit, and memory/CPU caps (`SANDBOX_MEMORY`, `SANDBOX_CPUS`,
  `SANDBOX_PIDS_LIMIT`).
- **No bytecode litter** - `PYTHONPYCACHEPREFIX` sends `compileall` output to `/tmp`.

Docker access: `docker-compose.yml` no longer mounts `/var/run/docker.sock` into the API
container. A narrow `tecnativa/docker-socket-proxy` sidecar exposes only the endpoints the
launcher needs (`containers`, `images`, `start`, `ping`, `version`, `POST`); `exec`,
`build`, `secrets`, `volumes`, `networks`, `swarm`, `system` and `auth` are denied. The API
talks to it via `SANDBOX_DOCKER_HOST=tcp://docker-proxy:2375`. For stronger isolation on a
host that may run genuinely untrusted workloads, use rootless Docker and point
`SANDBOX_DOCKER_HOST=unix:///run/user/1000/docker.sock` (or the rootless `DOCKER_HOST`).
Containerized deployments must also set `SANDBOX_HOST_WORKSPACE_DIR` and
`SANDBOX_HOST_CACHE_DIR` so bind-mount sources are host paths (compose does this).

Residual risk: a socket proxy still permits creating containers with arbitrary mounts, and
the Docker daemon API remains powerful. Treat the sandbox host as dedicated/trusted, keep
the proxy off public networks, and prefer rootless Docker for untrusted multi-tenant use.

## Development
```bash
uv sync                 # single dependency source: pyproject.toml + uv.lock
uv run pytest           # unit tests (no LLM, Docker or Qdrant needed)
uv run ruff check app tests skills scripts
uv run ruff format --check app tests skills scripts
uv run pytest tests/test_skills_package.py
```

CI (`.github/workflows/ci.yml`) runs lint, format check and the full test suite on every
push and pull request.

## Why this stack?
LangGraph > CrewAI for prod: explicit state, retries, conditional edges, Postgres checkpoint.
Qwen 3B needs constrained outputs: we use json mode + Pydantic validation.

## Production checklist
Done: API-key auth + rate/concurrency admission control, request caps, fail-closed review,
compile gate, terminal SSE status contract, sandbox isolation (non-root, offline tests,
caps/pids/memory limits), 404-without-creation reads, single dependency source, non-root
image, CI, static test/source coherence gate, deterministic CLI acceptance tests, test design gate,
deterministic engineering-skill routing, security and definition-of-done gates,
durable runs (SQLite queue/events/checkpoints, startup recovery, cancellation),
structured JSON logs with request/run correlation IDs and Prometheus `/metrics`,
Docker socket proxy for the sandbox launcher (rootless Docker recommended for untrusted hosts).

Remaining:
- [ ] Multi-replica: move the in-process rate limiter/concurrency cap and run queue to
  shared services (Redis/Postgres) before horizontal scaling
- [ ] Put Ollama behind vLLM for scale
- [ ] Human-in-the-loop interrupt before git push (only if automated `git push` is added)
- [ ] Rootless Docker deployment baked into the default production host runbook
