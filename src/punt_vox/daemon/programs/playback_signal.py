"""Transport control signals: the loop's end-of-part advance and the user's steps.

``Rotate`` is the loop's end-of-part auto-advance: it moves whichever source is
active on to the part that follows, or stops playback after the last one, unless
the start that ended has been replaced or playback is paused.
``StepForward``/``StepBack`` are the user's transport next/prev.
Each calls a :class:`PlaybackSource` member, so no signal tests the
type of the source.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from punt_vox.daemon.programs.lifecycle_signal import TurnOff
    from punt_vox.daemon.programs.playback_source import Cue, PlaybackSource
    from punt_vox.daemon.programs.suspension import PlaybackSuspension

__all__ = ["Rotate", "StepBack", "StepForward"]


@final
@dataclass(frozen=True, slots=True)
class Rotate:
    """Move on from the start of a part that ended, if it is current and not paused.

    A step or a switch may be applied between the end and this command, and it
    may have started the same part again; a pause may land there too, and a paused
    album never moves on by itself. So the command names the cue that ended and
    carries the suspension, and both checks run here, on the single writer, where
    nothing can come between them and the move. It carries the stop too, for the end
    of the program: a track finished while the last one played is still found here.
    """

    ended: Cue
    suspension: PlaybackSuspension
    off: TurnOff

    @property
    def interrupts(self) -> bool:
        """An applied advance is a cursor change like any other."""
        return True

    def apply(self, source: PlaybackSource, /) -> bool:
        """Move on, or go idle after the last part; ``False`` if replaced or held."""
        if source.cue is not self.ended or self.suspension.is_paused:
            return False
        return source.rotate() or self.off.apply(source)


@final
@dataclass(frozen=True, slots=True)
class StepForward:
    """User transport next: go to the part that the end of this one would go to."""

    @property
    def interrupts(self) -> bool:
        """A user next acts now: the loop kills the current track and plays anew."""
        return True

    def apply(self, source: PlaybackSource, /) -> bool:
        """Step forward; return whether playback moved.

        A step with no part to go to is a no-op (``False``), so the single writer
        leaves the current track playing.
        """
        return source.step_forward()


@final
@dataclass(frozen=True, slots=True)
class StepBack:
    """User transport prev: go to the part before, or start this one again."""

    @property
    def interrupts(self) -> bool:
        """A user prev acts now: the loop kills the current track and plays anew."""
        return True

    def apply(self, source: PlaybackSource, /) -> bool:
        """Step back; return whether a part was started.

        With none before, that is the same part from its beginning, so the single
        writer interrupts the loop there too.
        """
        return source.step_back()
