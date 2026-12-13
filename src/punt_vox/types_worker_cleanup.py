"""What the daemon's startup cleanup of leftover worker resources left undone."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self, cast

__all__ = ["CleanupReport"]


@dataclass(frozen=True, slots=True)
class CleanupReport:
    """One line per cleanup step that did not run or did not finish.

    The daemon removes the tmux sessions and credential brokers an earlier
    daemon left behind. A step that fails is only logged and never stops
    the daemon, so this report is how a client learns the step did not run.
    No problems means every step finished.
    """

    problems: tuple[str, ...] = ()

    @classmethod
    def pending(cls) -> Self:
        """Return the report for a daemon whose cleanup has not been recorded."""
        return cls(("startup cleanup has not run",))

    @classmethod
    def from_wire(cls, raw: object) -> Self:
        """Build a report from a daemon reply; raise on a malformed one.

        Raises:
            ValueError: If *raw* is not a mapping of a list of problem lines.
        """
        if not isinstance(raw, Mapping):
            raise ValueError("worker cleanup reply is not a mapping")
        # Wire boundary: JSON yields object until each item is narrowed below.
        problems = cast("Mapping[str, object]", raw).get("problems")
        if not isinstance(problems, list):
            raise ValueError("worker cleanup reply has no list of problems")
        lines = cast("list[object]", problems)
        if not all(isinstance(line, str) for line in lines):
            raise ValueError("worker cleanup reply has a problem that is not text")
        return cls(tuple(str(line) for line in lines))

    def to_wire(self) -> dict[str, object]:
        """Return the JSON-ready mapping the ``worker_result`` frame carries."""
        return {"problems": list(self.problems)}

    def finished(self) -> bool:
        """Return whether every cleanup step ran to the end."""
        return not self.problems

    def and_then(self, later: CleanupReport) -> CleanupReport:
        """Return the report of two steps that ran one after the other."""
        return CleanupReport(self.problems + later.problems)
