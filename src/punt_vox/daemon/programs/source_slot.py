"""The ``SourceSlot`` protocol -- the role of whatever holds the active source.

Control signals and the status projection read or swap the active source
through this role, never through the single-writer channel that fills it, so
the domain depends on nothing outside itself.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from punt_vox.daemon.programs.playback_source import PlaybackSource

__all__ = ["SourceSlot"]


class SourceSlot(Protocol):
    """The one slot holding the active source: read by status, swapped by a switch."""

    @property
    def source(self) -> PlaybackSource:
        """Return the active source held in this slot."""
        ...

    def retarget(self, source: PlaybackSource) -> None:
        """Swap the active source (a switch, or idle on stop)."""
        ...
