"""The ``PlaybackSource`` protocol -- the source the loop and channel animate.

The daemon plays exactly one source at a time: a :class:`SelectionPlayback`
over the catalog's finished parts, or :class:`IdlePlayback` when nothing plays.
Both satisfy this interface, so the single-writer channel and the playback
loop drive either without testing its type. A source never generates and
never reads creation: it plays what is in the catalog.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from punt_vox.daemon.programs.part import Part

__all__ = ["PlaybackSource"]


@runtime_checkable
class PlaybackSource(Protocol):
    """The source the loop plays and the channel retargets."""

    @property
    def playing(self) -> Part | None:
        """Return the Part currently playing, or ``None``."""
        ...

    def rotate(self) -> None:
        """Advance the cursor to another Part (auto-advance, next, or skip)."""
        ...

    def step_forward(self) -> bool:
        """Move the cursor to the next part; return whether it moved."""
        ...

    def step_back(self) -> bool:
        """Move the cursor to the previous part; return whether it moved."""
        ...

    @property
    def advances_on_end(self) -> bool:
        """Whether the loop should auto-advance this source on a track end."""
        ...

    @property
    def is_off(self) -> bool:
        """Whether this source is the idle one, refusing transport steps."""
        ...
