"""A real voxd tells an mpv that crashed from one ended by a service stop."""

from __future__ import annotations

import os
import signal
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from .test_call_e2e import _daemon, _daemon_log, _log_contains, _log_path

if TYPE_CHECKING:
    from collections.abc import Generator

pytestmark = pytest.mark.call_e2e

_CRASHED = "mpv crashed; music playback degraded"
_READY = "mpv ready"
_RECOVERED = "mpv outcome=recovered"
_LOG_TIMEOUT_S = 15.0

# Serves the IPC socket like mpv and, like mpv, ends on SIGTERM.
_STAND_IN = """#!{python}
import os, pathlib, socket, sys
path = next(a.split("=", 1)[1] for a in sys.argv if a.startswith("--input-ipc-server="))
pathlib.Path(path).unlink(missing_ok=True)
server = socket.socket(socket.AF_UNIX)
server.bind(path)
server.listen()
pathlib.Path({pid_file!r}).write_text(str(os.getpid()))
connection, _ = server.accept()
while connection.recv(4096):
    pass
"""


@pytest.fixture
def mpv_env(voxd_env: dict[str, str]) -> Generator[dict[str, str]]:
    """Give the daemon a short home: a Unix socket path holds about 100 bytes."""
    with tempfile.TemporaryDirectory(prefix="vox-", dir="/tmp") as home:
        yield {**voxd_env, "HOME": home}


@pytest.fixture
def mpv_pid_file(tmp_path: Path, voxd_env: dict[str, str]) -> Path:
    """Put a stand-in mpv on the daemon's PATH; return the file naming its pid."""
    pid_file = tmp_path / "mpv.pid"
    mpv = Path(voxd_env["PATH"]) / "mpv"
    mpv.write_text(_STAND_IN.format(python=sys.executable, pid_file=str(pid_file)))
    mpv.chmod(0o755)
    return pid_file


def test_a_service_stop_reports_no_mpv_crash(
    mpv_env: dict[str, str], mpv_pid_file: Path
) -> None:
    """systemd signals the whole service, so mpv is gone before voxd stops."""
    log = _log_path(mpv_env)
    with _daemon(mpv_env):
        assert _log_contains(log, _READY, timeout_s=_LOG_TIMEOUT_S), _daemon_log(
            mpv_env
        )
        os.kill(int(mpv_pid_file.read_text()), signal.SIGTERM)
        time.sleep(0.3)  # voxd sees the closed socket before its own signal lands.

    stopped = _daemon_log(mpv_env)
    assert "voxd stopped" in stopped
    assert _CRASHED not in stopped


def test_an_mpv_that_dies_under_a_running_daemon_is_reported_and_restarted(
    mpv_env: dict[str, str], mpv_pid_file: Path
) -> None:
    log = _log_path(mpv_env)
    with _daemon(mpv_env):
        assert _log_contains(log, _READY, timeout_s=_LOG_TIMEOUT_S), _daemon_log(
            mpv_env
        )
        first = int(mpv_pid_file.read_text())
        os.kill(first, signal.SIGKILL)
        assert _log_contains(log, _RECOVERED, timeout_s=_LOG_TIMEOUT_S), _daemon_log(
            mpv_env
        )
        assert _CRASHED in _daemon_log(mpv_env)
        assert int(mpv_pid_file.read_text()) != first
