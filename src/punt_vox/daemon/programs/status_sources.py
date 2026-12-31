"""The roles the status projection reads: a selection, the engine, a fault holder.

The projection answers "what is playing, how far is it, and what is wrong?" from
these roles alone, so it never depends on the cursor, the mpv supervisor, or the
track-health record that fill them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, final, runtime_checkable

if TYPE_CHECKING:
    from punt_vox.core.types.programs.playback_fault import PlaybackFault
    from punt_vox.core.types.programs.playback_position import PlaybackPosition
    from punt_vox.daemon.programs.part import Part

__all__ = [
    "EngineStatus",
    "FaultSource",
    "Place",
    "SelectionStatus",
    "TrackFaultSource",
]


@final
@dataclass(frozen=True, slots=True)
class Place:
    """Where the playing track is in its program, at one moment.

    ``number`` counts from 1, up to ``of``. It is ``None`` when nothing plays, and
    while the playing track is no longer in the program.
    """

    number: int | None
    of: int
    has_next: bool  # whether a next would move to another start


@runtime_checkable
class SelectionStatus(Protocol):
    """A source playing a Selection, as status sees it; the idle source is not one."""

    # None is the documented "nothing plays" contract.
    @property
    def playing(self) -> Part | None:
        """Return the part under the cursor, or ``None``."""
        ...

    def place(self) -> Place:
        """Return where the playing track is in its program."""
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


class EngineStatus(FaultSource, Protocol):
    """The audio process, as status sees it: its fault and where in a part it is."""

    # None is the documented "nothing is known" contract.
    def position_for(self, part: Part | None) -> PlaybackPosition | None:
        """Return how far into *part* playback is, or ``None``."""
        ...


class TrackFaultSource(Protocol):
    """Anything that holds the last fault of the loads, told apart by part."""

    # None is the documented "nothing wrong with this part" contract.
    def fault_for(self, part: Part | None) -> PlaybackFault | None:
        """Return the standing fault unless it is about a track other than *part*."""
        ...
