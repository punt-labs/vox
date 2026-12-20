"""Say what authority one queued discard job carries."""

from __future__ import annotations

from enum import Enum, auto, unique
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping


@unique
class DiscardMode(Enum):
    """What the person behind a discard job asked for.

    The mode is a field of the queued job and nothing else: it is never
    stored on a worker's record or keyed by worker id, so it dies with the
    job whether the job ran, failed to start or was dropped, and a later
    request cannot inherit it.
    """

    #: A stop's own cleanup. A failed launch's half-made directory is debris;
    #: any other worker's unsaved work keeps it.
    AUTOMATIC = auto()
    #: ``retire`` without ``--force``: unsaved work keeps the worktree, always.
    RETIRE = auto()
    #: ``retire --force``: the person chose to discard unsaved work too.
    FORCE = auto()

    def marker(self, outcome: Literal["skipped", "error"]) -> str:
        """Name the report marker that records a refusal or a failure.

        A person's refusal or failure is not debt an ordinary stop may
        collect: it has its own marker, which no automatic retry reads.
        """
        owner = "discard" if self is DiscardMode.AUTOMATIC else "retire"
        return f"{owner}_{outcome}"

    @staticmethod
    def ran(mode: DiscardMode, report: Mapping[str, object]) -> bool:
        """Say whether the worker ran, given its last report.

        Only an automatic discard treats a failed launch as debris.
        """
        return mode is not DiscardMode.AUTOMATIC or "launch_error" not in report
