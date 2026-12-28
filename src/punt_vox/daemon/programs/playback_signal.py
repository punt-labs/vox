"""Transport control signals: the loop's end-of-part advance and the user's steps.

``Rotate`` is the loop's end-of-part auto-advance: it advances whichever source
is active, wrapping at the end, unless the start that ended has been replaced
or playback is paused.
``StepForward``/``StepBack`` are the user's transport next/prev: they walk the
ordered pool by one; next stalls at the last part and prev starts the first one
again. Each calls a :class:`PlaybackSource` member, so no signal tests the
type of the source.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from punt_vox.daemon.programs.playback_source import Cue, PlaybackSource
    from punt_vox.daemon.programs.suspension import PlaybackSuspension

__all__ = ["Rotate", "StepBack", "StepForward"]


@final
@dataclass(frozen=True, slots=True)
class Rotate:
    """Advance past the start of a part that ended, if it is current and not paused.

    A step or a switch may be applied between the end and this command, and it
    may have started the same part again; a pause may land there too, and a paused
    album never moves on by itself. So the command names the cue that ended and
    carries the suspension, and both checks run here, on the single writer, where
    nothing can come between them and the move.
    """

    ended: Cue
    suspension: PlaybackSuspension

    @property
    def interrupts(self) -> bool:
        """An applied advance is a cursor change like any other."""
        return True

    def apply(self, source: PlaybackSource, /) -> bool:
        """Advance the source; return ``False`` if the cue was replaced or is held."""
        if source.cue is not self.ended or self.suspension.is_paused:
            return False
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
    """User transport prev: step the cursor back, or start the first part again."""

    @property
    def interrupts(self) -> bool:
        """A user prev acts now: the loop kills the current track and plays anew."""
        return True

    def apply(self, source: PlaybackSource, /) -> bool:
        """Step back; return whether a part was started.

        At the first part that is the same part from its beginning, so the single
        writer interrupts the loop there too.
        """
        return source.step_back()
