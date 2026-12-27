"""A timed-out tmux client raises an error that handlers of RuntimeError still catch."""

from __future__ import annotations

import subprocess
import time
from unittest.mock import patch

import pytest

from punt_vox.core.types.worker_deadlines import WorkerDeadlines
from punt_vox.daemon.workers.command import run_worker_tmux
from punt_vox.daemon.workers.command_timeout import WorkerCommandTimeoutError


def test_the_timeout_error_is_a_runtime_error() -> None:
    assert issubclass(WorkerCommandTimeoutError, RuntimeError)


def test_an_unscoped_timeout_raises_the_timeout_error() -> None:
    expired = subprocess.TimeoutExpired(["tmux"], 1.0)
    with (
        patch("punt_vox.daemon.workers.command.subprocess.run", side_effect=expired),
        pytest.raises(WorkerCommandTimeoutError),
    ):
        run_worker_tmux("list-sessions", check=False)


def test_another_client_failure_is_a_plain_runtime_error() -> None:
    failed = subprocess.CalledProcessError(1, ["tmux"])
    with (
        patch("punt_vox.daemon.workers.command.subprocess.run", side_effect=failed),
        pytest.raises(RuntimeError) as caught,
    ):
        run_worker_tmux("list-sessions", check=False)

    assert not isinstance(caught.value, WorkerCommandTimeoutError)


def test_repeated_starts_share_one_start_budget() -> None:
    """A tmux that refuses slowly must not outlast the client's start request."""
    clock = [0.0]
    limits: list[float] = []

    def refuse_slowly(
        argv: list[str], *, timeout: float, **_options: object
    ) -> subprocess.CompletedProcess[str]:
        limits.append(timeout)
        clock[0] += min(timeout, 6.0)
        return subprocess.CompletedProcess(
            argv, 1, stdout="", stderr="server exited unexpectedly\n"
        )

    with (
        patch("punt_vox.daemon.workers.command.subprocess.run", refuse_slowly),
        patch.object(time, "monotonic", lambda: clock[0]),
        pytest.raises(RuntimeError),
    ):
        run_worker_tmux("new-session", check=True)

    assert limits == [15.0, 9.0, 3.0]
    assert clock[0] == WorkerDeadlines.PROVIDER_START


def test_a_scoped_start_that_times_out_is_not_blamed_on_systemd() -> None:
    expired = subprocess.TimeoutExpired(["systemd-run"], 15.0)
    with (
        patch("punt_vox.daemon.workers.command._scoped", return_value=True),
        patch("punt_vox.daemon.workers.command.subprocess.run", side_effect=expired),
        pytest.raises(WorkerCommandTimeoutError, match="timed out"),
    ):
        run_worker_tmux("new-session", check=True)
