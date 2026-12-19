"""Deployment hardening defaults: Docker socket proxy and secret hygiene."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_compose_routes_api_through_docker_proxy_not_host_socket():
    compose = (ROOT / "docker-compose.yml").read_text()
    socket_lines = [line for line in compose.splitlines() if "/var/run/docker.sock" in line]
    assert len(socket_lines) == 1, "only the proxy may mount the socket"
    assert "tecnativa/docker-socket-proxy" in compose
    assert "SANDBOX_DOCKER_HOST=tcp://docker-proxy:2375" in compose
    api_section = compose.split("  api:", 1)[1].split("\nvolumes:", 1)[0]
    assert "/var/run/docker.sock" not in api_section
    assert "EXEC: 0" in compose
    assert "SECRETS: 0" in compose
    assert "VOLUMES: 0" in compose
    assert "SANDBOX_HOST_WORKSPACE_DIR" in compose


def test_env_file_remains_untracked_and_example_has_no_real_secrets():
    gitignore = (ROOT / ".gitignore").read_text().splitlines()
    assert ".env" in gitignore
    assert ".data/" in gitignore
    example = (ROOT / ".env.example").read_text()
    assert "OPENROUTER_API_KEY=sk-" not in example
    assert "SANDBOX_DOCKER_HOST" in example
    assert "RUN_DB_PATH" in example
