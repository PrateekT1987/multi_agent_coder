"""Locked-down execution of generated projects inside ephemeral Docker containers.

Security model (generated code is untrusted):

* the *only* execution path is a throwaway container - there is no host fallback;
  if the Docker daemon is unreachable the run fails instead of running code locally
* the test phase has **no network** (dependencies are installed in a separate,
  explicitly networked phase into a per-project cache)
* the container runs as the invoking uid/gid, never root, so generated files and
  caches stay owned by the host user
* ``--cap-drop ALL``, ``no-new-privileges``, a read-only root filesystem, a pids
  limit, and memory/CPU caps bound what a runaway test can do
"""

import hashlib
import logging
import os
import threading
import time
import uuid
from pathlib import Path

import docker
from app.core.config import settings
from app.core.observability import METRICS

logger = logging.getLogger(__name__)

SANDBOX_MOUNT = "/ws"
DEPS_MOUNT = "/deps"
FALLBACK_IMAGE = "python:3.11-slim"

# Only touching paths inside the writable mount: never follow symlinks out of it.
CLEANUP = (
    "find /ws -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null; "
    "rm -rf /ws/.pytest_cache /ws/.coverage 2>/dev/null; "
    "rm -f /ws/*.db /ws/*.sqlite /ws/*.sqlite3 2>/dev/null"
)

_client: docker.DockerClient | None = None
_client_lock = threading.Lock()


def get_client() -> docker.DockerClient | None:
    """Return a live Docker client, or None. A failed client is never cached."""
    global _client
    with _client_lock:
        if _client is None:
            try:
                host = settings.sandbox_docker_host.strip()
                candidate = docker.DockerClient(base_url=host) if host else docker.from_env()
                candidate.ping()
            except Exception as e:
                logger.warning("Docker daemon unavailable: %s", e)
                METRICS.inc("sandbox_runs_total", labels={"outcome": "daemon_unavailable"})
                return None
            _client = candidate
        return _client


def reset_client() -> None:
    """Drop the cached client (used by tests and after a daemon restart)."""
    global _client
    with _client_lock:
        _client = None


def sandbox_status() -> dict:
    dc = get_client()
    return {"available": dc is not None}


def sandbox_user() -> str:
    """Run as the calling user, never root: no root-owned files on the host."""
    if settings.sandbox_user:
        return settings.sandbox_user
    uid = getattr(os, "getuid", lambda: 1000)()
    gid = getattr(os, "getgid", lambda: 1000)()
    return f"{uid}:{gid}"


def _resolve_image(dc: docker.DockerClient) -> tuple[str, bool]:
    """Return (image, needs_pytest). Fall back to slim only if the image is absent."""
    image = settings.sandbox_image
    try:
        dc.images.get(image)
        return image, False
    except Exception:
        logger.warning("Sandbox image %s not found; falling back to %s", image, FALLBACK_IMAGE)
        return FALLBACK_IMAGE, True


def _requirements_digest(project_root: Path, image: str) -> str | None:
    """Hash the *effective* requirements so reinstalls only happen on real changes."""
    req = project_root / "requirements.txt"
    if not req.is_file():
        return None
    try:
        raw = req.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return None
    return hashlib.sha256((image + "\n" + "\n".join(lines)).encode()).hexdigest()[:16]


def _project_cache(project_root: Path) -> Path:
    # Docker bind mounts require absolute host paths.
    cache = (settings.sandbox_cache_dir / project_root.name).resolve()
    (cache / "deps").mkdir(parents=True, exist_ok=True)
    return cache


def _deps_ready(cache: Path, digest: str) -> bool:
    stamp = cache / "stamp"
    try:
        return stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == digest
    except OSError:
        return False


def _host_mount_path(path: Path, local_root: Path, host_root: str) -> Path:
    """Translate a container-local path to the daemon host path when configured."""
    if not host_root.strip():
        return path
    try:
        rel = path.resolve().relative_to(local_root.resolve())
    except ValueError:
        return path
    return Path(host_root).expanduser().resolve() / rel


def _container_kwargs(
    *,
    image: str,
    project_root: Path,
    deps_dir: Path,
    shell_command: str,
    name: str,
    allow_network: bool,
) -> dict:
    """Every security flag lives here so the policy is auditable in one place."""
    project_mount = _host_mount_path(
        project_root, settings.workspace_dir, settings.sandbox_host_workspace_dir
    )
    deps_mount = _host_mount_path(deps_dir, settings.sandbox_cache_dir, settings.sandbox_host_cache_dir)
    return {
        "image": image,
        "name": name,
        "command": ["sh", "-c", shell_command],
        "volumes": {
            str(project_mount): {"bind": SANDBOX_MOUNT, "mode": "rw"},
            str(deps_mount): {"bind": DEPS_MOUNT, "mode": "rw"},
        },
        "working_dir": SANDBOX_MOUNT,
        "detach": True,
        "remove": False,
        "network_disabled": not allow_network,
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "pids_limit": settings.sandbox_pids_limit,
        "mem_limit": settings.sandbox_memory,
        "memswap_limit": settings.sandbox_memory,
        "nano_cpus": int(settings.sandbox_cpus * 1_000_000_000),
        "read_only": True,
        "tmpfs": {"/tmp": "rw,noexec,nosuid,size=64m"},
        "user": sandbox_user(),
        "environment": {
            "HOME": "/tmp",
            "PYTHONPATH": DEPS_MOUNT,
            "PYTHONDONTWRITEBYTECODE": "1",
            # compileall honours sys.pycache_prefix: bytecode never lands in /ws
            "PYTHONPYCACHEPREFIX": "/tmp/pycache",
            "PIP_NO_CACHE_DIR": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        },
    }


def _run_container(
    dc: docker.DockerClient,
    *,
    image: str,
    project_root: Path,
    deps_dir: Path,
    shell_command: str,
    timeout: float,
    allow_network: bool,
) -> tuple[int, str, bool]:
    """Run one container and always remove it. Returns (exit_code, logs, timed_out)."""
    name = f"coder-sandbox-{uuid.uuid4().hex[:8]}"
    kwargs = _container_kwargs(
        image=image,
        project_root=project_root,
        deps_dir=deps_dir,
        shell_command=shell_command,
        name=name,
        allow_network=allow_network,
    )
    try:
        container = dc.containers.run(**kwargs)
    except Exception as e:
        logger.error("Sandbox container failed to start: %s", e)
        return -1, f"Sandbox error: {e}", False

    try:
        result = container.wait(timeout=max(1, int(timeout)))
        logs = container.logs().decode("utf-8", errors="ignore")
        return int(result.get("StatusCode", -1)), logs, False
    except Exception as e:
        logger.warning("Sandbox container %s timed out or failed: %s", name, e)
        return -1, f"Command timed out after {int(timeout)}s", True
    finally:
        try:
            container.remove(force=True)
        except Exception:
            logger.debug("Could not remove sandbox container %s", name)


def _install_command(image_needs_pytest: bool) -> str:
    cmd = (
        "pip install -q --disable-pip-version-check --no-cache-dir "
        f"--target {DEPS_MOUNT} -r {SANDBOX_MOUNT}/requirements.txt"
    )
    if image_needs_pytest:
        cmd += f" && pip install -q --disable-pip-version-check --no-cache-dir --target {DEPS_MOUNT} pytest"
    return cmd + " || echo 'dependency install failed (continuing)'"


def _record_sandbox(started: float, result: dict) -> None:
    outcome = "success" if result.get("success") else "failure"
    if result.get("unavailable"):
        outcome = "unavailable"
    METRICS.inc("sandbox_runs_total", labels={"outcome": outcome})
    METRICS.observe("sandbox_run_duration_seconds", time.monotonic() - started, labels={"outcome": outcome})


def run_in_sandbox(
    project_name: str, command: str, timeout: int | None = None, compile_gate: bool = False
) -> dict:
    """Execute ``command`` in a locked-down container and return logs + exit code."""
    started = time.monotonic()
    timeout = timeout or settings.sandbox_timeout
    if compile_gate:
        # deterministic quality gate: no .py file may fail bytecode compilation
        command = f"python -m compileall -q . && {command}"

    from app.tools.file_tools import get_project_root

    project_root = get_project_root(project_name)

    dc = get_client()
    if dc is None:
        # Never fall back to the host: generated code is untrusted.
        return {
            "exit_code": -1,
            "success": False,
            "unavailable": True,
            "logs": (
                "Sandbox unavailable: the Docker daemon is not reachable. "
                "Refusing to execute generated code on the host."
            ),
        }

    try:
        image, needs_pytest = _resolve_image(dc)
    except Exception as e:
        return {"exit_code": -1, "success": False, "unavailable": True, "logs": f"Sandbox error: {e}"}

    deadline = time.monotonic() + timeout
    cache = _project_cache(project_root)
    deps_dir = cache / "deps"
    digest = _requirements_digest(project_root, image)
    install_logs = ""

    if digest and not _deps_ready(cache, digest):
        if settings.sandbox_install_with_network:
            remaining = deadline - time.monotonic()
            if remaining <= 1:
                return {"exit_code": -1, "success": False, "logs": "Command timed out before install"}
            code, install_logs, _ = _run_container(
                dc,
                image=image,
                project_root=project_root,
                deps_dir=deps_dir,
                shell_command=_install_command(needs_pytest),
                timeout=remaining,
                allow_network=True,
            )
            # Best effort, like the previous `|| true`: a broken requirement is a
            # test failure to repair, not a sandbox failure.
            if code == 0:
                (cache / "stamp").write_text(digest, encoding="utf-8")
            else:
                logger.warning("Dependency install failed for %s", project_name)
        else:
            install_logs = "Dependency install skipped: sandbox network installs are disabled."

    remaining = deadline - time.monotonic()
    if remaining <= 1:
        return {
            "exit_code": -1,
            "success": False,
            "logs": f"{install_logs}\nCommand timed out after {timeout}s",
        }

    inner = f"{command}; __s=$?; {CLEANUP}; exit $__s"
    exit_code, logs, _ = _run_container(
        dc,
        image=image,
        project_root=project_root,
        deps_dir=deps_dir,
        shell_command=inner,
        timeout=remaining,
        allow_network=settings.sandbox_allow_network,
    )
    combined = f"{install_logs}\n{logs}".strip() if install_logs else logs
    result = {"exit_code": exit_code, "logs": combined[-20000:], "success": exit_code == 0}
    _record_sandbox(started, result)
    return result
