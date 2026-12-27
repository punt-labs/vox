"""Run tmux control clients without tying their server to the daemon cgroup."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from punt_vox.core.types.worker_deadlines import WorkerDeadlines
from punt_vox.daemon.process_env import child_environment
from punt_vox.daemon.workers.command_timeout import WorkerCommandTimeoutError
from punt_vox.daemon.workers.startup_probes import StartupProbes

__all__ = ["run_worker_tmux", "tmux_server_exited"]

# A refused start waits out one server's exit, so a second try nearly always
# meets a new server; the limit only stops a loop against a broken tmux.
_START_ATTEMPTS = 5


def run_worker_tmux(
    *args: str, check: bool, input_text: str = ""
) -> subprocess.CompletedProcess[str]:
    """Run one tmux client, given no credential values in its arguments.

    A new server is scoped separately, while the client keeps normal daemon
    child cleanup; service scopes require systemd 254+ and a user manager.
    A new session that meets a server shutting down is asked for again.
    """
    argv = ["tmux", "-L", "vox-workers", "-f", "/dev/null", *args]
    environment = child_environment(os.environ)
    scoped = _scoped(args)
    try:
        if scoped:
            environment.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
            argv[:0] = [
                "systemd-run",
                "--user",
                "--scope",
                "--quiet",
                "--expand-environment=no",
                "--",
            ]
        run = _start_session if args[0] == "new-session" else _client
        result = run(argv, environment, input_text)
        if check:
            result.check_returncode()
    except subprocess.SubprocessError as exc:
        raise _failure(exc, scoped=scoped) from None
    return result


def tmux_server_exited(result: subprocess.CompletedProcess[str]) -> bool:
    """Return whether a client lost the race with its server shutting down.

    The server exits when its last session ends. A client that meets that exit
    did nothing: a read finds no session, and a new session was not created.
    """
    return (
        result.returncode != 0 and result.stderr.strip() == "server exited unexpectedly"
    )


def _start_session(
    argv: list[str], environment: dict[str, str], input_text: str
) -> subprocess.CompletedProcess[str]:
    """Ask for a session again while a server is exiting.

    Every attempt draws on one PROVIDER_START budget: the client gives up after
    the sum of the start's phases, and must not miss a session made after that.
    """
    deadline = time.monotonic() + WorkerDeadlines.PROVIDER_START
    result = _client(argv, environment, input_text)
    for _ in range(_START_ATTEMPTS - 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not tmux_server_exited(result):
            break
        result = _client(argv, environment, input_text, remaining)
    return result


def _client(
    argv: list[str],
    environment: dict[str, str],
    input_text: str,
    seconds: float = WorkerDeadlines.PROVIDER_START,
) -> subprocess.CompletedProcess[str]:
    """Run one tmux client to its end and return what it printed."""
    return subprocess.run(
        argv,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        input=input_text,
        timeout=StartupProbes.timeout(seconds),
    )


def _scoped(args: tuple[str, ...]) -> bool:
    """Return whether these arguments start a server from inside a service."""
    if args[0] != "new-session" or sys.platform != "linux":
        return False
    try:
        return ".service" in Path("/proc/self/cgroup").read_text()
    except OSError:
        raise RuntimeError("Cannot identify the worker service cgroup") from None


def _failure(exc: subprocess.SubprocessError, *, scoped: bool) -> RuntimeError:
    """Name a failed client without its arguments, which may carry values."""
    if scoped:
        return RuntimeError(
            "Worker scope launch failed: requires systemd 254+ with "
            "--expand-environment=no and a running user manager"
        )
    if isinstance(exc, subprocess.TimeoutExpired):
        return WorkerCommandTimeoutError("Worker tmux operation timed out")
    return RuntimeError("Worker tmux operation failed")
