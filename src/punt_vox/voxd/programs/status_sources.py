"""The roles the status projection reads: a playing selection and a fault holder.

The projection answers "what is playing, and what is wrong?" from these two
roles alone, so it never depends on the cursor, the mpv supervisor, or the
track-health record that fill them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from punt_vox.core.types.programs.playback_fault import PlaybackFault

__all__ = ["FaultSource", "SelectionStatus"]


@runtime_checkable
class SelectionStatus(Protocol):
    """A source playing a Selection, as status sees it; the idle source is not one."""

    # None is the documented "nothing plays" contract.
    def place(self) -> tuple[int, int] | None:
        """Return ``(position, size)`` of the playing track, or ``None``."""
        ...

    # None is the documented "no current fault" contract.
    @property
    def read_fault(self) -> str | None:
        """Return an album read fault while a part plays, else ``None``."""
        ...

    # None is the documented "still playing" contract: there is no reason.
    @property
    def stopped_reason(self) -> str | None:
        """Return why nothing plays, or ``None`` while a part is playing."""
        ...


class FaultSource(Protocol):
    """Anything that holds one standing playback fault, or none."""

    # None is the documented "healthy" contract.
    @property
    def fault(self) -> PlaybackFault | None:
        """Return the standing fault, or ``None`` when healthy."""
        ...
