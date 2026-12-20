"""Observe the OS process group remaining after a tmux pane stops."""

from __future__ import annotations

import os
import platform
import subprocess
import time
from typing import Self, final

from punt_vox.daemon.workers.darwin_process_table import DarwinProcessTable
from punt_vox.daemon.workers.pane_exit_timeout import PaneExitTimeoutError
from punt_vox.daemon.workers.startup_probes import StartupProbes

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
            live = DarwinProcessTable(self._group).has_live_members(remaining)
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
