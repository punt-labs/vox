"""A timed-out tmux client raises an error that handlers of RuntimeError still catch."""

from __future__ import annotations

import subprocess
from unittest.mock import patch

import pytest

from punt_vox.daemon.workers.command import WorkerCommand
from punt_vox.daemon.workers.command_timeout import WorkerCommandTimeoutError


def test_the_timeout_error_is_a_runtime_error() -> None:
    assert issubclass(WorkerCommandTimeoutError, RuntimeError)


def test_an_unscoped_timeout_raises_the_timeout_error() -> None:
    expired = subprocess.TimeoutExpired(["tmux"], 1.0)
    with (
        patch("punt_vox.daemon.workers.command.subprocess.run", side_effect=expired),
        pytest.raises(WorkerCommandTimeoutError),
    ):
        WorkerCommand("list-sessions").run(check=False)


def test_another_client_failure_is_a_plain_runtime_error() -> None:
    failed = subprocess.CalledProcessError(1, ["tmux"])
    with (
        patch("punt_vox.daemon.workers.command.subprocess.run", side_effect=failed),
        pytest.raises(RuntimeError) as caught,
    ):
        WorkerCommand("list-sessions").run(check=False)

    assert not isinstance(caught.value, WorkerCommandTimeoutError)
