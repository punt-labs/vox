"""Distinguish confirmed tmux session loss from unavailable status."""

from __future__ import annotations

import os
import platform
import subprocess
import time
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.workers.darwin_process_table import group_has_live_members
from punt_vox.daemon.workers.pane_exit_timeout import PaneExitTimeoutError
from punt_vox.daemon.workers.startup_probes import StartupProbes

if TYPE_CHECKING:
    from subprocess import CompletedProcess


__all__ = ["PaneProcessGroup", "TmuxProbe"]


# Seconds between process-table scans while a member of the group is still live.
_RESCAN_PAUSE = 0.1


@final
class PaneProcessGroup:
    """Wait for a separate worker group without signaling it."""

    __slots__ = ("_group",)
    _group: int

    def __new__(cls, group: int) -> Self:
        """Bind the process group to observe."""
        self = super().__new__(cls)
        self._group = group
        return self

    def wait_for_exit(self) -> None:
        """Wait within the stop budget for the group's processes to exit."""
        if self._group == os.getpgrp():
            raise RuntimeError("Worker pane must have its own process group")
        deadline = time.monotonic() + StartupProbes.timeout(3)
        while not self._exited(deadline):
            if time.monotonic() >= deadline:
                raise PaneExitTimeoutError("Worker pane did not exit after stop")
            time.sleep(0.01)

    def _exited(self, deadline: float) -> bool:
        try:
            os.killpg(self._group, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            # Darwin also returns EPERM for groups made up only of zombies, and
            # for a group part way through exiting. A live member is therefore
            # not an error: report "not yet" and let the caller's deadline end
            # the wait, so a slow exit says so instead of leaking the errno.
            if platform.system() != "Darwin":
                raise
            return self._darwin_exited(deadline)
        return False

    def _darwin_exited(self, deadline: float) -> bool:
        """Report whether the process table shows no live member of the group."""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        try:
            live = group_has_live_members(self._group, remaining)
        except subprocess.TimeoutExpired:
            # The scan's timeout is the budget left, so it expires at the
            # deadline: the budget running out, not a failed scan. A scan that
            # fails earlier still propagates.
            if time.monotonic() < deadline:
                raise
            return False
        if live:
            self._pause_before_rescan(deadline)
        return not live

    @staticmethod
    def _pause_before_rescan(deadline: float) -> None:
        """Sleep between scans, never past the deadline.

        The scan itself took time, so the budget is measured again here, not
        before the scan. A full process-table listing is not worth repeating
        every 10 ms.
        """
        budget = deadline - time.monotonic()
        if budget > 0:
            time.sleep(min(_RESCAN_PAUSE, budget))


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
