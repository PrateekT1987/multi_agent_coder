"""Sandbox isolation policy: no host fallback, non-root, no network at test time."""

import os

import pytest

from app.core.config import settings
from app.tools import file_tools, sandbox


class FakeContainer:
    def __init__(self, code: int = 0, logs: bytes = b""):
        self.code = code
        self._logs = logs
        self.removed = False

    def wait(self, timeout=None):
        return {"StatusCode": self.code}

    def logs(self):
        return self._logs

    def remove(self, force=False):
        self.removed = True


class FakeDocker:
    """Records every `containers.run` call so the security flags can be asserted."""

    def __init__(self, code: int = 0, logs: bytes = b"3 passed"):
        self.calls: list[dict] = []
        self.containers = self
        self.code = code
        self._logs = logs

    def run(self, **kwargs):
        self.calls.append(kwargs)
        return FakeContainer(self.code, self._logs)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(file_tools, "WORKSPACE", tmp_path.resolve())
    monkeypatch.setattr(settings, "sandbox_cache_dir", tmp_path / "cache")
    monkeypatch.setattr(settings, "sandbox_timeout", 30)
    monkeypatch.setattr(settings, "sandbox_user", "1000:1000")
    return tmp_path


@pytest.fixture
def docker(monkeypatch):
    dc = FakeDocker()
    monkeypatch.setattr(sandbox, "get_client", lambda: dc)
    monkeypatch.setattr(sandbox, "_resolve_image", lambda client: ("agent-sandbox:py3.11", False))
    return dc


def test_test_phase_is_hardened_and_offline(workspace, docker):
    file_tools.write_file("demo", "src/main.py", "print(1)")

    result = sandbox.run_in_sandbox("demo", "python -m pytest -q")

    assert result["success"] is True
    assert len(docker.calls) == 1
    call = docker.calls[0]
    assert call["network_disabled"] is True
    assert call["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in call["security_opt"]
    assert call["read_only"] is True
    assert "/tmp" in call["tmpfs"]
    assert call["user"] == "1000:1000"
    assert call["pids_limit"] == settings.sandbox_pids_limit
    assert call["mem_limit"] == settings.sandbox_memory
    assert call["nano_cpus"] == int(settings.sandbox_cpus * 1_000_000_000)
    assert call["environment"]["PYTHONPATH"] == "/deps"
    assert call["environment"]["PYTHONDONTWRITEBYTECODE"] == "1"
    assert call["environment"]["PYTHONPYCACHEPREFIX"] == "/tmp/pycache"
    # the only writable mounts are the project and the dependency cache
    assert set(call["volumes"]) == {
        str(workspace / "demo"),
        str(workspace / "cache" / "demo" / "deps"),
    }
    assert all(os.path.isabs(path) for path in call["volumes"])


def test_never_executes_on_host_without_docker(workspace, monkeypatch):
    monkeypatch.setattr(sandbox, "get_client", lambda: None)
    file_tools.write_file("demo", "src/main.py", "print(1)")

    result = sandbox.run_in_sandbox("demo", "touch /ws/host-pwned")

    assert result["unavailable"] is True
    assert result["success"] is False
    assert "refusing to execute" in result["logs"].lower()
    assert not (workspace / "demo" / "host-pwned").exists()


def test_dependency_install_gets_network_but_tests_do_not(workspace, docker):
    file_tools.write_file("demo", "requirements.txt", "pytest>=8.0\n")
    file_tools.write_file("demo", "src/main.py", "print(1)")

    result = sandbox.run_in_sandbox("demo", "python -m pytest -q")

    assert result["success"] is True
    assert len(docker.calls) == 2
    install, test = docker.calls
    assert install["network_disabled"] is False
    assert "pip install" in install["command"][2]
    assert "-r /ws/requirements.txt" in install["command"][2]
    assert test["network_disabled"] is True
    assert "pip install" not in test["command"][2]


def test_fallback_image_installs_pytest_in_the_networked_phase(workspace, monkeypatch):
    dc = FakeDocker()
    monkeypatch.setattr(sandbox, "get_client", lambda: dc)
    monkeypatch.setattr(sandbox, "_resolve_image", lambda client: ("python:3.11-slim", True))
    file_tools.write_file("demo", "requirements.txt", "requests>=2.31\n")
    file_tools.write_file("demo", "src/main.py", "print(1)")

    sandbox.run_in_sandbox("demo", "python -m pytest -q")

    install = dc.calls[0]
    assert install["network_disabled"] is False
    assert "pytest" in install["command"][2]
    assert dc.calls[1]["network_disabled"] is True


def test_dependencies_are_cached_by_requirements_hash(workspace, docker):
    file_tools.write_file("demo", "requirements.txt", "pytest>=8.0\n")
    file_tools.write_file("demo", "src/main.py", "print(1)")

    sandbox.run_in_sandbox("demo", "python -m pytest -q")
    assert len(docker.calls) == 2

    docker.calls.clear()
    sandbox.run_in_sandbox("demo", "python -m pytest -q")
    assert len(docker.calls) == 1, "unchanged requirements must not reinstall"

    file_tools.write_file("demo", "requirements.txt", "pytest>=8.0\nrequests>=2.31\n")
    docker.calls.clear()
    sandbox.run_in_sandbox("demo", "python -m pytest -q")
    assert len(docker.calls) == 2, "changed requirements must reinstall"


def test_compile_gate_runs_before_the_test_command(workspace, docker):
    file_tools.write_file("demo", "src/main.py", "print(1)")

    sandbox.run_in_sandbox("demo", "python -m pytest -q", compile_gate=True)

    shell = docker.calls[0]["command"][2]
    assert "python -m compileall -q ." in shell
    assert shell.index("compileall") < shell.index("pytest")


def test_failed_container_returns_failure_not_exception(workspace, monkeypatch):
    dc = FakeDocker(code=1, logs=b"1 failed")
    monkeypatch.setattr(sandbox, "get_client", lambda: dc)
    monkeypatch.setattr(sandbox, "_resolve_image", lambda client: ("agent-sandbox:py3.11", False))
    file_tools.write_file("demo", "src/main.py", "print(1)")

    result = sandbox.run_in_sandbox("demo", "python -m pytest -q")

    assert result == {"exit_code": 1, "logs": "1 failed", "success": False}


def test_containers_are_always_removed(workspace, monkeypatch):
    removed: list[FakeContainer] = []

    class TrackingDocker(FakeDocker):
        def run(self, **kwargs):
            self.calls.append(kwargs)
            container = FakeContainer(0, b"ok")
            removed.append(container)
            return container

    dc = TrackingDocker()
    monkeypatch.setattr(sandbox, "get_client", lambda: dc)
    monkeypatch.setattr(sandbox, "_resolve_image", lambda client: ("agent-sandbox:py3.11", False))
    file_tools.write_file("demo", "src/main.py", "print(1)")

    sandbox.run_in_sandbox("demo", "true")

    assert removed and removed[0].removed is True


def test_sandbox_user_defaults_to_invoking_uid(workspace, monkeypatch):
    monkeypatch.setattr(settings, "sandbox_user", "")
    expected = f"{os.getuid()}:{os.getgid()}"
    assert sandbox.sandbox_user() == expected


def test_client_uses_configured_docker_host(monkeypatch):
    seen: dict[str, str] = {}

    class FakeClient:
        def ping(self):
            return True

    def fake_from_env():
        raise AssertionError("from_env must not be used when SANDBOX_DOCKER_HOST is set")

    def fake_client(base_url=None):
        seen["base_url"] = base_url
        return FakeClient()

    monkeypatch.setattr(settings, "sandbox_docker_host", "tcp://docker-proxy:2375")
    monkeypatch.setattr(sandbox.docker, "from_env", fake_from_env)
    monkeypatch.setattr(sandbox.docker, "DockerClient", fake_client)
    sandbox.reset_client()
    try:
        assert sandbox.get_client() is not None
        assert seen["base_url"] == "tcp://docker-proxy:2375"
    finally:
        sandbox.reset_client()


def test_host_mount_paths_are_mapped_for_containerized_api(workspace, docker, monkeypatch):
    monkeypatch.setattr(settings, "workspace_dir", workspace)
    monkeypatch.setattr(settings, "sandbox_cache_dir", workspace / "cache")
    monkeypatch.setattr(settings, "sandbox_host_workspace_dir", str(workspace / "hostws"))
    monkeypatch.setattr(settings, "sandbox_host_cache_dir", str(workspace / "hostcache"))
    file_tools.write_file("demo", "src/main.py", "print(1)")

    sandbox.run_in_sandbox("demo", "true")

    call = docker.calls[0]
    assert set(call["volumes"]) == {
        str((workspace / "hostws" / "demo").resolve()),
        str((workspace / "hostcache" / "demo" / "deps").resolve()),
    }
