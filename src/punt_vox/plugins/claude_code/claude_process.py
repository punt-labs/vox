"""The Claude Code process a hook runs under."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["ClaudeProcess"]

_VARIABLE: Final = "CLAUDE_PID"
_INIT: Final = 1
_PS_TIMEOUT_S: Final = 5


@final
class ClaudeProcess:
    """The process id in ``CLAUDE_PID``, believed only of an ancestor.

    The variable can outlive its process or be inherited from another session,
    so the id counts only when that process is one this one descends from.
    """

    __slots__ = ("_parent_of", "_pid")

    _parent_of: Callable[[int], int]
    _pid: str

    def __new__(
        cls,
        pid: str,
        parent_of: Callable[[int], int] | None = None,  # None: ask the system.
    ) -> Self:
        """Take the claimed *pid*; *parent_of* returns a process's parent."""
        self = super().__new__(cls)
        self._pid = pid
        self._parent_of = parent_of or ClaudeProcess._parent
        return self

    @classmethod
    def from_environment(cls) -> Self:
        """Take the id from this process's environment; blank when it has none."""
        return cls(os.environ.get(_VARIABLE, ""))

    def agent_id(self) -> str:
        """Return the id as the main thread's agent id.

        Raises:
            ValueError: If it is absent, or not a live ancestor of this process.
            OSError: If the system cannot say what a process's parent is.
        """
        ancestor = os.getppid()
        while ancestor > _INIT:
            if str(ancestor) == self._pid:
                return self._pid
            ancestor = self._parent_of(ancestor)
        msg = f"{_VARIABLE} is absent or is not a live ancestor of the hook"
        raise ValueError(msg)

    @staticmethod
    def _parent(pid: int) -> int:
        """Return the parent of *pid*, or 0 when *pid* has gone."""
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        except FileNotFoundError:
            return ClaudeProcess._parent_from_ps(pid)
        # The command name is in parentheses and may hold spaces and parentheses.
        return int(stat.rpartition(")")[2].split()[1])

    @staticmethod
    def _parent_from_ps(pid: int) -> int:
        """Return the parent of *pid* where there is no ``/proc``, as on macOS."""
        try:
            done = subprocess.run(
                ["/bin/ps", "-ax", "-o", "pid=,ppid="],
                capture_output=True,
                text=True,
                timeout=_PS_TIMEOUT_S,
                check=True,
            )
        except subprocess.SubprocessError as exc:
            msg = "ps did not answer"
            raise OSError(msg) from exc
        rows = (line.split() for line in done.stdout.splitlines())
        parents = {int(row[0]): int(row[1]) for row in rows}
        return parents.get(pid, 0)
