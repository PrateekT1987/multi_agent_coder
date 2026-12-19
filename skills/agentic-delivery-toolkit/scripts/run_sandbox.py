#!/usr/bin/env python3
"""Run project tests inside a locked-down, throwaway Docker container.

Ports ``app/tools/sandbox.py`` using only the ``docker`` CLI and the standard
library. The generated project is untrusted:

* no host fallback - if Docker is unavailable the run fails closed
* dependency installation happens in a separate, explicitly networked phase
  into a per-project cache; the test phase has no network by default
* containers run as the invoking uid/gid, never root
* ``--cap-drop ALL``, ``no-new-privileges``, read-only root filesystem,
  bounded /tmp tmpfs, pids, memory and CPU caps
* cleanup removes bytecode and test artifacts from the writable workspace only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

SANDBOX_MOUNT = "/ws"
DEPS_MOUNT = "/deps"
DEFAULT_IMAGE = "agent-sandbox:py3.11"
FALLBACK_IMAGE = "python:3.11-slim"
DEFAULT_TIMEOUT = 300
DEFAULT_MEMORY = "1g"
DEFAULT_CPUS = "1.0"
DEFAULT_PIDS = 256

CLEANUP = (
    "find . -name '*.py[co]' -delete 2>/dev/null; "
    "find . -depth -type d -name __pycache__ -delete 2>/dev/null; "
    "find .pytest_cache -delete 2>/dev/null; "
    "find . -maxdepth 1 -type f \\( -name '.coverage' -o -name '*.db' -o -name '*.sqlite*' \\) "
    "-delete 2>/dev/null"
)


def sandbox_user() -> str:
    if hasattr(os, "getuid") and hasattr(os, "getgid"):
        return f"{os.getuid()}:{os.getgid()}"
    return "1000:1000"


def _run_docker(args: list[str], timeout: float | None = None) -> tuple[int, str, bool]:
    """Run a docker CLI command. Returns (exit_code, combined_output, timed_out)."""
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") + (exc.stderr or "")
        return -1, f"Command timed out after {int(timeout or 0)}s\n{out}", True
    except FileNotFoundError:
        return -1, "docker CLI not found on PATH", False
    output = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, output, False


def docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    code, _, _ = _run_docker(["docker", "info"], timeout=10)
    return code == 0


def resolve_image(image: str = DEFAULT_IMAGE) -> tuple[str, bool]:
    """Return (image, needs_pytest). Fall back to slim only if the image is absent."""
    code, _, _ = _run_docker(["docker", "image", "inspect", image], timeout=15)
    if code == 0:
        return image, False
    return FALLBACK_IMAGE, True


def requirements_digest(project_root: Path, image: str) -> str | None:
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


def container_args(
    *,
    image: str,
    project_root: Path,
    deps_dir: Path,
    shell_command: str,
    name: str,
    allow_network: bool,
    user: str,
    memory: str = DEFAULT_MEMORY,
    cpus: str = DEFAULT_CPUS,
    pids_limit: int = DEFAULT_PIDS,
) -> list[str]:
    """Build the docker run invocation; every security flag lives here.

    Kept as a pure function so the isolation policy is auditable and testable.
    """
    network = "bridge" if allow_network else "none"
    return [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--network",
        network,
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--pids-limit",
        str(pids_limit),
        "--memory",
        memory,
        "--memory-swap",
        memory,
        "--cpus",
        str(cpus),
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=64m",
        "--user",
        user,
        "-v",
        f"{project_root}:{SANDBOX_MOUNT}:rw",
        "-v",
        f"{deps_dir}:{DEPS_MOUNT}:rw",
        "-w",
        SANDBOX_MOUNT,
        "-e",
        "HOME=/tmp",
        "-e",
        f"PYTHONPATH={DEPS_MOUNT}",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-e",
        "PYTHONPYCACHEPREFIX=/tmp/pycache",
        "-e",
        "PIP_NO_CACHE_DIR=1",
        "-e",
        "PIP_DISABLE_PIP_VERSION_CHECK=1",
        image,
        "sh",
        "-c",
        shell_command,
    ]


def _run_container(
    *,
    image: str,
    project_root: Path,
    deps_dir: Path,
    shell_command: str,
    timeout: float,
    allow_network: bool,
    user: str,
    memory: str,
    cpus: str,
    pids_limit: int,
) -> tuple[int, str, bool]:
    name = f"coder-sandbox-{uuid.uuid4().hex[:8]}"
    args = container_args(
        image=image,
        project_root=project_root,
        deps_dir=deps_dir,
        shell_command=shell_command,
        name=name,
        allow_network=allow_network,
        user=user,
        memory=memory,
        cpus=cpus,
        pids_limit=pids_limit,
    )
    code, logs, timed_out = _run_docker(args, timeout=timeout)
    if timed_out:
        _run_docker(["docker", "rm", "-f", name], timeout=15)
    return code, logs, timed_out


def _install_command(image_needs_pytest: bool) -> str:
    cmd = (
        "pip install -q --disable-pip-version-check --no-cache-dir "
        f"--target {DEPS_MOUNT} -r {SANDBOX_MOUNT}/requirements.txt"
    )
    if image_needs_pytest:
        cmd += f" && pip install -q --disable-pip-version-check --no-cache-dir --target {DEPS_MOUNT} pytest"
    return cmd + " || echo 'dependency install failed (continuing)'"


def run_in_sandbox(
    project: str | Path,
    command: str = "pytest -v",
    *,
    timeout: int = DEFAULT_TIMEOUT,
    image: str = DEFAULT_IMAGE,
    memory: str = DEFAULT_MEMORY,
    cpus: str = DEFAULT_CPUS,
    pids_limit: int = DEFAULT_PIDS,
    cache_dir: str | Path = ".sandbox-cache",
    install_with_network: bool = True,
    allow_network: bool = False,
    compile_gate: bool = False,
    user: str | None = None,
) -> dict:
    """Execute ``command`` in a locked-down container and return logs + exit code."""
    root = Path(project).expanduser().resolve()
    if not root.is_dir():
        return {
            "exit_code": -1,
            "success": False,
            "unavailable": False,
            "logs": f"Project directory does not exist: {root}",
        }

    if compile_gate:
        command = f"python -m compileall -q . && {command}"

    if not docker_available():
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
        resolved_image, needs_pytest = resolve_image(image)
    except Exception as exc:  # pragma: no cover - defensive
        return {
            "exit_code": -1,
            "success": False,
            "unavailable": True,
            "logs": f"Sandbox error: {exc}",
        }

    run_user = user or sandbox_user()
    cache_root = Path(cache_dir).expanduser().resolve() / root.name
    deps_dir = cache_root / "deps"
    deps_dir.mkdir(parents=True, exist_ok=True)

    digest = requirements_digest(root, resolved_image)
    install_logs = ""
    if digest and not (
        (cache_root / "stamp").is_file()
        and (cache_root / "stamp").read_text(encoding="utf-8").strip() == digest
    ):
        if install_with_network:
            code, install_out, _ = _run_container(
                image=resolved_image,
                project_root=root,
                deps_dir=deps_dir,
                shell_command=_install_command(needs_pytest),
                timeout=timeout,
                allow_network=True,
                user=run_user,
                memory=memory,
                cpus=cpus,
                pids_limit=pids_limit,
            )
            install_logs = install_out
            if code == 0:
                (cache_root / "stamp").write_text(digest, encoding="utf-8")
        else:
            install_logs = "Dependency install skipped: sandbox network installs are disabled."

    inner = f"{command}; __s=$?; {CLEANUP}; exit $__s"
    exit_code, logs, _ = _run_container(
        image=resolved_image,
        project_root=root,
        deps_dir=deps_dir,
        shell_command=inner,
        timeout=timeout,
        allow_network=allow_network,
        user=run_user,
        memory=memory,
        cpus=cpus,
        pids_limit=pids_limit,
    )
    combined = f"{install_logs}\n{logs}".strip() if install_logs else logs
    return {
        "exit_code": exit_code,
        "success": exit_code == 0,
        "unavailable": False,
        "logs": combined[-20000:],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Project directory to test")
    parser.add_argument("--command", default="pytest -v", help="Test command to run inside the sandbox")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="Timeout in seconds")
    parser.add_argument("--image", default=DEFAULT_IMAGE, help="Sandbox image")
    parser.add_argument("--memory", default=DEFAULT_MEMORY, help="Container memory limit")
    parser.add_argument("--cpus", default=DEFAULT_CPUS, help="Container CPU limit")
    parser.add_argument("--pids-limit", type=int, default=DEFAULT_PIDS, help="Container pids limit")
    parser.add_argument("--cache-dir", default=".sandbox-cache", help="Dependency cache directory")
    parser.add_argument("--no-network-install", action="store_true", help="Skip network install phase")
    parser.add_argument("--allow-network", action="store_true", help="Allow network during test phase")
    parser.add_argument("--no-compile-gate", action="store_true", help="Skip compileall preflight")
    parser.add_argument("--user", default=None, help="Container uid:gid (default: invoking user)")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")
    args = parser.parse_args(argv)

    result = run_in_sandbox(
        args.project,
        args.command,
        timeout=args.timeout,
        image=args.image,
        memory=args.memory,
        cpus=args.cpus,
        pids_limit=args.pids_limit,
        cache_dir=args.cache_dir,
        install_with_network=not args.no_network_install,
        allow_network=args.allow_network,
        compile_gate=not args.no_compile_gate,
        user=args.user,
    )
    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        print(result["logs"])
        print("PASS" if result["success"] else "FAIL")

    if result["success"]:
        return 0
    return 2 if result.get("unavailable") else 1


if __name__ == "__main__":
    raise SystemExit(main())
