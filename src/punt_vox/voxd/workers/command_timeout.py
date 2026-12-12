"""The error for a tmux command that did not answer within its limit."""

from __future__ import annotations


class WorkerCommandTimeoutError(RuntimeError):
    """A tmux command outlived its limit, so its effect is unknown."""
