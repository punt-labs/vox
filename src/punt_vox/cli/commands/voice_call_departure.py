"""Why ``vox call`` is leaving a call, and the exit status that says so."""

from __future__ import annotations

import signal
from typing import Final, NamedTuple, Self

__all__ = ["Departure"]

_STATUS_LOST_CODE: Final = 3  # Distinct from 1, a call that failed.


class Departure(NamedTuple):
    """The cause ``vox call`` names as it exits, and the status it exits with."""

    cause: str
    code: int

    @classmethod
    def interrupted(cls) -> Self:
        """Leave after a Ctrl-C, with the shell's 128 + SIGINT status."""
        return cls("interrupted", 128 + signal.SIGINT)

    @classmethod
    def signalled(cls, arrived: signal.Signals) -> Self:
        """Leave after *arrived*, with the shell's 128 + signal status."""
        return cls(arrived.name, 128 + arrived)

    @classmethod
    def status_lost(cls, cause: str) -> Self:
        """Leave because voxd's answer about the call was lost, for *cause*."""
        return cls(cause, _STATUS_LOST_CODE)
