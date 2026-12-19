from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # LLM backend: "ollama" (local) or "openrouter" (hosted, OpenAI-compatible)
    llm_provider: str = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5-coder:3b"  # Chose your own prefered model
    openrouter_base_url: str = "https://openrouter.ai/api/v1"  # Chose  your own prefered Provider
    openrouter_api_key: str = ""
    openrouter_model: str = "nvidia/nemotron-3-ultra-550b-a55b:free"  # Chose your own prefered model
    embed_model: str = (
        "nomic-embed-text"  # embeddings always via local Ollama        #Chose your own prefered model
    )
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "codebase"
    postgres_dsn: str = "postgresql://postgres:postgres@localhost:5432/agentdb"
    redis_url: str = "redis://localhost:6379/0"

    # Local runs default to ./workspace; docker-compose sets /app/workspace
    workspace_dir: Path = Path("workspace")
    sandbox_image: str = "agent-sandbox:py3.11"
    max_iterations: int = 6
    file_revise_limit: int = 2  # reviewer REVISEs per file before auto-approve
    sandbox_timeout: int = 300
    # Sandbox isolation. Generated code never runs on the host and never as root.
    sandbox_memory: str = "1g"
    sandbox_cpus: float = 1.0
    sandbox_pids_limit: int = 256
    sandbox_user: str = ""  # empty => invoking uid:gid
    sandbox_cache_dir: Path = Path(".sandbox-cache")
    sandbox_install_with_network: bool = True  # deps are installed in a separate phase
    sandbox_allow_network: bool = False  # the test phase itself has no network
    # Optional explicit Docker endpoint (rootless or remote daemon/proxy). When
    # empty, the docker SDK uses DOCKER_HOST / the local socket as usual.
    sandbox_docker_host: str = ""
    # When the API runs in a container, the Docker daemon sees host paths, not
    # the API container's /app/workspace and /app/.sandbox-cache paths.
    sandbox_host_workspace_dir: str = ""
    sandbox_host_cache_dir: str = ""
    # Deterministic acceptance tests parsed from the task spec (CLI tasks only)
    acceptance_tests: bool = True
    acceptance_test_timeout: int = 30
    # Engineering skills distilled from addyosmani/agent-skills and static gates
    skills_enabled: bool = True
    skills_max_chars: int = 2000
    skills_card_chars: int = 700
    static_gates: bool = True
    llm_num_ctx: int = 8192
    llm_num_predict: int = 4096
    llm_request_timeout: int = 1200  # seconds; bounds pathological generations

    # API security / admission control (secure by default: no keys => /run is closed)
    api_keys: str = ""  # comma-separated; callers send X-API-Key
    rate_limit_per_minute: int = 10  # per key, on /run endpoints
    max_concurrent_runs: int = 2
    run_timeout: int = 3600  # wall-clock cap for a whole graph run (seconds)

    # Durable runs: SQLite-backed job queue, events and checkpoints (single
    # API/worker replica). Set the paths explicitly in Docker to a volume.
    run_db_path: Path = Path(".data/runs.sqlite3")
    checkpoint_db_path: Path = Path(".data/checkpoints.sqlite3")
    run_worker_poll_interval: float = 0.5  # seconds; wake-ups also happen on submit/finish
    run_recover_on_startup: bool = True

    # Observability
    log_level: str = "INFO"

    # Langfuse
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
settings.workspace_dir.mkdir(parents=True, exist_ok=True)
settings.sandbox_cache_dir.mkdir(parents=True, exist_ok=True)
