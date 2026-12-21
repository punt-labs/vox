"""Distinguish confirmed tmux session loss from unavailable status."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.workers.pane_process_group import PaneProcessGroup

if TYPE_CHECKING:
    from subprocess import CompletedProcess


@final
class TmuxProbe:
    """Classify checked tmux liveness responses."""

    __slots__ = ("_result",)
    _result: CompletedProcess[str]

    def __new__(cls, result: CompletedProcess[str]) -> Self:
        """Classify the tmux liveness *result*."""
        self = super().__new__(cls)
        self._result = result
        return self

    def missing(self) -> bool:
        """Identify an absent session or absent local server socket."""
        result = self._result
        if result.returncode == 0:
            return False
        error = result.stderr.strip()
        if error.startswith(
            ("can't find session:", "no such session", "no server running on ")
        ):
            return True
        if error.startswith("error connecting to ") and error.endswith(
            "(No such file or directory)"
        ):
            return True
        raise RuntimeError("Worker tmux liveness probe failed")

    def pane_alive(self) -> bool:
        """Return liveness only when tmux reports a definite pane state."""
        if self.missing():
            return False
        match self._result.stdout.strip():
            case "0":
                return True
            case "1":
                return False
            case _:
                raise RuntimeError("Worker tmux liveness probe returned no pane state")

    @staticmethod
    def wait_for_exit(group: int) -> None:
        """Wait for the worker pane's separate process group to disappear."""
        PaneProcessGroup(group).wait_for_exit()
