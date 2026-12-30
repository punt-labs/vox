"""The ``PlaybackSource`` protocol -- the source the loop and channel animate.

The daemon plays exactly one source at a time: a :class:`SelectionPlayback`
over the catalog's finished parts, or :class:`IdlePlayback` when nothing plays.
Both satisfy this interface, so the single-writer channel and the playback
loop drive either without testing its type. A source never generates and
never reads creation: it plays what is in the catalog.

A source says what plays with a :class:`Cue`, which stands for one start of one
part.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, final, runtime_checkable

from punt_vox.daemon.programs.part import Part

__all__ = ["Cue", "PlaybackSource"]


@final
@dataclass(frozen=True, slots=True, eq=False)
class Cue:
    """One start of one part, equal only to itself.

    A cursor makes a new cue each time it moves or starts its part again, so two
    starts of the same part are told apart, as two parts are. An end belongs to
    the cue it was loaded for, and advances nothing once another has replaced it.
    """

    part: Part


@runtime_checkable
class PlaybackSource(Protocol):
    """The source the loop plays and the channel retargets."""

    @property
    def playing(self) -> Part | None:
        """Return the Part currently playing, or ``None``."""
        ...

    # None is the documented "nothing plays" contract.
    @property
    def cue(self) -> Cue | None:
        """Return the current start of the playing Part, or ``None``."""
        ...

    @property
    def has_next(self) -> bool:
        """Return whether :meth:`step_forward` would move the cursor."""
        ...

    def rotate(self) -> bool:
        """Move on after the end of a part; ``False`` once the program is over."""
        ...

    def step_forward(self) -> bool:
        """Move the cursor to the next part; return whether it moved."""
        ...

    def step_back(self) -> bool:
        """Move the cursor to the part before, or start the playing one again.

        Return whether a part was started.
        """
        ...

    @property
    def is_off(self) -> bool:
        """Whether this source is the idle one, refusing transport steps."""
        ...
