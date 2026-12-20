"""Transport control signals: the loop's end-of-part advance and the user's steps.

``Rotate`` is the loop's end-of-part auto-advance: it advances whichever source
is active, wrapping at the end. ``StepForward``/``StepBack`` are the user's
transport next/prev: they walk the ordered pool by one and stall at the
boundary. Each calls a :class:`PlaybackSource` member, so no signal tests the
type of the source.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from punt_vox.daemon.programs.playback_source import PlaybackSource

__all__ = ["Rotate", "StepBack", "StepForward"]


@final
@dataclass(frozen=True, slots=True)
class Rotate:
    """Advance to another Part (the loop's end-of-part advance, or a skip)."""

    @property
    def interrupts(self) -> bool:
        """A user skip acts now; the loop's own track-end advance sees no player."""
        return True

    def apply(self, source: PlaybackSource, /) -> bool:
        """Advance whichever source is active."""
        source.rotate()
        return True


@final
@dataclass(frozen=True, slots=True)
class StepForward:
    """User transport next: step the cursor forward, stalling at the last part."""

    @property
    def interrupts(self) -> bool:
        """A user next acts now: the loop kills the current track and plays anew."""
        return True

    def apply(self, source: PlaybackSource, /) -> bool:
        """Step forward; return whether playback moved.

        A step that stalls at the last slot is a no-op (``False``), so the single
        writer leaves the current track playing.
        """
        return source.step_forward()


@final
@dataclass(frozen=True, slots=True)
class StepBack:
    """User transport prev: step the cursor back, stalling at the first part."""

    @property
    def interrupts(self) -> bool:
        """A user prev acts now: the loop kills the current track and plays anew."""
        return True

    def apply(self, source: PlaybackSource, /) -> bool:
        """Step back; return whether playback moved.

        A step that stalls at the first slot is a no-op (``False``), so the single
        writer leaves the current track playing.
        """
        return source.step_back()
