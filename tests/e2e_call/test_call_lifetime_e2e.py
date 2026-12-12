"""A call belongs to voxd: how it ends is logged, and a CLI that leaves says so.

The agent holds each call open, so only the CLI exiting, the daemon stopping or
the call's own time limit can end it.
"""

from __future__ import annotations

import asyncio
import json
import signal
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from .fake_agent import FakeConvAIAgent
from .fake_rest import FakeConvAIRest
from .steps import SendUserTranscript, Step, WaitForLogLine
from .test_call_e2e import (
    _STOP_TIMEOUT_S,
    _daemon,
    _log_contains,
    _log_path,
    _script,
    _vox,
)

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.call_e2e

_LIVE_TIMEOUT_S = 30.0
_EXIT_TIMEOUT_S = 20.0
_HOLD_S = 90.0  # Longer than any test here waits for the agent.


def _held_open(log: Path) -> tuple[Step, ...]:
    """The agent speaks once, then holds the call until something else ends it."""
    return (
        SendUserTranscript("hello"),
        WaitForLogLine(log, "never logged", timeout_s=_HOLD_S),
    )


def _place(env: dict[str, str], script: Path, *extra: str) -> subprocess.Popen[str]:
    """Start ``vox call`` on its own, not waiting for it."""
    return subprocess.Popen(
        [sys.executable, "-m", "punt_vox", "call", "--script", str(script), *extra],
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _await_live(env: dict[str, str], call: subprocess.Popen[str]) -> None:
    if not _log_contains(_log_path(env), "Call live: ", timeout_s=_LIVE_TIMEOUT_S):
        call.kill()
        out, err = call.communicate(timeout=_EXIT_TIMEOUT_S)
        raise AssertionError(f"the call never went live\n{out}\n{err}")


def _lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip()]


def _status(env: dict[str, str]) -> dict[str, object]:
    status = _vox(env, "call", "status", "--json", timeout=_STOP_TIMEOUT_S)
    assert status.returncode == 0, status.stdout + status.stderr
    return cast("dict[str, object]", json.loads(status.stdout))


def _end_lines(env: dict[str, str]) -> list[str]:
    log = _log_path(env).read_text(errors="replace")
    return [line for line in log.splitlines() if "Call ended: " in line]


async def _scenario[T](env: dict[str, str], run: Callable[[dict[str, str]], T]) -> T:
    """Run *run* against a daemon and a fake agent that holds its call open.

    The daemon is stopped when *run* returns, so a caller reads the daemon's
    log afterwards to see what its shutdown did.
    """
    async with FakeConvAIAgent(_held_open(_log_path(env))) as agent:
        with FakeConvAIRest(agent.signed_url) as rest:
            env = {**env, "VOX_CONVAI_BASE_URL": rest.base_url}
            with _daemon(env):
                return await asyncio.to_thread(run, env)


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP])
def test_a_stop_signal_to_vox_call_says_the_call_is_still_live_and_leaves_it_live(
    tmp_path: Path, voxd_env: dict[str, str], number: signal.Signals
) -> None:
    script = _script(tmp_path)

    def run(env: dict[str, str]) -> tuple[int, str, dict[str, object]]:
        call = _place(env, script)
        _await_live(env, call)
        call.send_signal(number)
        _, err = call.communicate(timeout=_EXIT_TIMEOUT_S)
        still = _status(env)
        stop = _vox(env, "call", "stop", timeout=_STOP_TIMEOUT_S)
        assert stop.returncode == 0, stop.stdout + stop.stderr
        return call.returncode, err, still

    code, err, still = asyncio.run(_scenario(voxd_env, run))

    assert still["state"] == "live", still
    assert code == 128 + number, err
    (line,) = _lines(err)
    assert "still live" in line, line
    assert "vox call status" in line, line
    assert "vox call stop" in line, line


def test_the_daemon_stopping_logs_the_end_of_a_live_call_and_seals_its_trace(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    script = _script(tmp_path)

    def run(env: dict[str, str]) -> str:
        call = _place(env, script)
        _await_live(env, call)
        trace = str(_status(env)["trace"])
        call.kill()
        call.communicate(timeout=_EXIT_TIMEOUT_S)
        return trace

    trace = asyncio.run(_scenario(voxd_env, run))

    (ended,) = _end_lines(voxd_env)
    assert "reason daemon-shutdown" in ended, ended
    rows = [json.loads(row) for row in Path(trace).read_text().splitlines()]
    assert rows[-1]["type"] == "call_end", rows[-1]
    assert rows[-1]["detail"]["reason"] == "daemon-shutdown", rows[-1]


def test_max_duration_makes_the_daemon_end_the_call_itself(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    script = _script(tmp_path)

    def run(env: dict[str, str]) -> tuple[int, str]:
        call = _place(env, script, "--max-duration", "3")
        out, err = call.communicate(timeout=_EXIT_TIMEOUT_S * 2)
        assert _log_contains(_log_path(env), "Call ended: ", timeout_s=10.0)
        return call.returncode, out + err

    code, report = asyncio.run(_scenario(voxd_env, run))

    assert code == 0, report
    assert "call ended" in report, report
    (ended,) = _end_lines(voxd_env)
    assert "reason max-duration" in ended, ended
