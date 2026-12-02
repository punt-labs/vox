"""Observe the OS process group remaining after a tmux pane stops."""

from __future__ import annotations

import os
import platform
import time
from typing import Self, final

from punt_vox.voxd.workers.darwin_process_table import DarwinProcessTable
from punt_vox.voxd.workers.startup_probes import StartupProbes

# Seconds a ps scan needs to finish under load; the table scan takes about 30 ms
# idle, so a quarter second leaves room without eating the 3 s stop budget.
_MIN_SCAN_BUDGET = 0.25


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
                raise RuntimeError("Worker pane did not exit after stop")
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
            remaining = deadline - time.monotonic()
            # A scan started with less than this left could time out and leak
            # that instead of the budget; the caller's deadline ends the wait.
            if remaining < _MIN_SCAN_BUDGET:
                return False
            return not DarwinProcessTable.has_live_members(self._group, remaining)
        return False
