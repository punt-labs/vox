"""The ``ControlSignal`` command interface -- one serialized source mutation.

Every mutation of the active playback source -- the loop's end-of-track
advance (``Rotate``), a user step (``StepForward``/``StepBack``), a switch to a
Selection (``SwitchSelection``) or a stop (``TurnOff``) -- is a ``ControlSignal``
posted to the single-consumer :class:`ControlChannel`. The consumer applies
signals one at a time, so no two commands ever interleave against a stale
source. Each signal is a typed command that knows its own transition (Command
pattern, PY-DP-11). Creation posts no signal: a finished track reaches playback
only through the catalog the source reads.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from punt_vox.daemon.programs.playback_source import PlaybackSource

__all__ = ["ControlSignal"]


class ControlSignal(Protocol):
    """A single command applied to the active source by the sole control consumer."""

    @property
    def interrupts(self) -> bool:
        """Whether applying this command should stop current playback at once.

        ``True`` for every signal the daemon posts today -- a skip, a step, a
        switch, a stop all act at once; a signal that must let the current
        track finish returns ``False``.
        """
        ...

    def apply(self, source: PlaybackSource, /) -> bool:
        """Apply this command's transition to ``source`` (positional-only write).

        Return whether the command took effect on playback. ``True`` means the
        current track should be interrupted when :attr:`interrupts` is set;
        ``False`` marks a no-op -- a next that stalled at the last track, or an
        advance for a start that was since replaced -- which must leave the current
        track playing untouched even though the command type nominally interrupts.
        """
        ...
