"""The error for a stopped pane whose process group outlived the wait."""

from __future__ import annotations


class PaneExitTimeoutError(RuntimeError):
    """The pane was told to stop but its process group outlived the wait."""
