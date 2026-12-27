"""A real voxd tells an mpv that crashed from one ended by a service stop."""

from __future__ import annotations

import os
import signal
import subprocess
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
# Longer than the 2 s voxd waits before it restarts an mpv that died.
_SPEECH_S = 5.0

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

# Speaks like espeak-ng, slowly: voxd cannot stop until the request is over.
_SLOW_SPEECH = """#!{python}
import pathlib, sys, time
if "--voices" in sys.argv:
    print("Pty Language Age/Gender VoiceName File Other Languages")
    print(" 5  en        --/M      English   en")
    sys.exit()
pathlib.Path({started!r}).touch()
time.sleep({seconds})
sys.exit(1)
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


def test_a_stop_that_waits_for_speech_does_not_restart_mpv(
    mpv_env: dict[str, str], mpv_pid_file: Path, tmp_path: Path
) -> None:
    """voxd ends an open request before its tasks, long after mpv is gone."""
    log = _log_path(mpv_env)
    started = tmp_path / "speaking"
    speech = Path(mpv_env["PATH"]) / "espeak-ng"
    speech.write_text(
        _SLOW_SPEECH.format(
            python=sys.executable, started=str(started), seconds=_SPEECH_S
        )
    )
    speech.chmod(0o755)
    with _daemon(mpv_env):
        assert _log_contains(log, _READY, timeout_s=_LOG_TIMEOUT_S), _daemon_log(
            mpv_env
        )
        first = int(mpv_pid_file.read_text())
        say = [sys.executable, "-m", "punt_vox", "say", "hello", "--provider", "espeak"]
        client = subprocess.Popen(
            say, env=mpv_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        deadline = time.monotonic() + _LOG_TIMEOUT_S
        while not started.exists():
            assert time.monotonic() < deadline, _daemon_log(mpv_env)
            time.sleep(0.05)
        os.kill(first, signal.SIGTERM)
        stopping = time.monotonic()
    took = time.monotonic() - stopping
    client.communicate(timeout=_LOG_TIMEOUT_S)

    stopped = _daemon_log(mpv_env)
    assert took > _SPEECH_S / 2, f"the stop was not held open: {took:.1f}s"
    assert "voxd stopped" in stopped
    assert _CRASHED not in stopped
    assert int(mpv_pid_file.read_text()) == first, "mpv was started again"
