"""A pane that outlives its stop wait is a RuntimeError with its own type."""

from __future__ import annotations

from punt_vox.daemon.workers.pane_exit_timeout import PaneExitTimeoutError


def test_a_pane_exit_timeout_is_a_runtime_error() -> None:
    assert issubclass(PaneExitTimeoutError, RuntimeError)
