"""The source the daemon holds when nothing plays -- a Null Object."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.playback_source import Cue

__all__ = ["IdlePlayback"]


@final
class IdlePlayback:
    """Play nothing: no part, no advance, and every step refused upstream."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create the idle source."""
        return super().__new__(cls)

    @property
    def playing(self) -> Part | None:
        """Return ``None``: nothing plays."""
        return None

    # None is the documented "nothing plays" contract.
    @property
    def cue(self) -> Cue | None:
        """Return ``None``: nothing was started, so nothing can end."""
        return None

    @property
    def has_next(self) -> bool:
        """Return ``False``: there is no program to go on with."""
        return False

    def rotate(self) -> bool:
        """Return ``False``: no program goes on."""
        return False

    def step_forward(self) -> bool:
        """Refuse a forward step: there is nothing to step through."""
        return False

    def step_back(self) -> bool:
        """Refuse a backward step: there is nothing to step through."""
        return False

    @property
    def is_off(self) -> bool:
        """Return ``True``: this is the idle source."""
        return True

    def __repr__(self) -> str:
        return "IdlePlayback()"
