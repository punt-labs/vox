"""The roles the status projection reads: a playing selection and a fault holder.

The projection answers "what is playing, and what is wrong?" from these two
roles alone, so it never depends on the cursor, the mpv supervisor, or the
track-health record that fill them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from punt_vox.core.types.programs.playback_fault import PlaybackFault
    from punt_vox.daemon.programs.part import Part

__all__ = ["FaultSource", "SelectionStatus", "TrackFaultSource"]


@runtime_checkable
class SelectionStatus(Protocol):
    """A source playing a Selection, as status sees it; the idle source is not one."""

    # None is the documented "nothing plays" contract.
    @property
    def playing(self) -> Part | None:
        """Return the part under the cursor, or ``None``."""
        ...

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


class TrackFaultSource(Protocol):
    """Anything that holds the last fault of the loads, told apart by part."""

    # None is the documented "nothing wrong with this part" contract.
    def fault_for(self, part: Part | None) -> PlaybackFault | None:
        """Return the standing fault unless it is about a track other than *part*."""
        ...
