"""The source the daemon holds when nothing plays -- a Null Object."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.programs.part import Part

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

    def rotate(self) -> None:
        """Do nothing: there is no cursor to move."""

    def step_forward(self) -> bool:
        """Refuse a forward step: there is nothing to step through."""
        return False

    def step_back(self) -> bool:
        """Refuse a backward step: there is nothing to step through."""
        return False

    @property
    def advances_on_end(self) -> bool:
        """Return ``False``: nothing plays, so nothing ends."""
        return False

    @property
    def is_off(self) -> bool:
        """Return ``True``: this is the idle source."""
        return True

    def __repr__(self) -> str:
        return "IdlePlayback()"
