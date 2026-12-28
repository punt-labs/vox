"""Look ahead to the source the queued starts and stops leave, to admit steps."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.lifecycle_signal import TurnOff
from punt_vox.daemon.programs.playback_signal import StepBack, StepForward
from punt_vox.daemon.programs.select_signal import SwitchSelection

if TYPE_CHECKING:
    from punt_vox.daemon.programs.control_signal import ControlSignal
    from punt_vox.daemon.programs.playback_source import PlaybackSource

__all__ = ["StepAdmission"]

_SOURCE_CHANGES = (SwitchSelection, TurnOff)


@final
class StepAdmission:
    """Keep the source each admitted, unapplied start or stop leaves."""

    __slots__ = ("_queued",)
    _queued: deque[PlaybackSource]

    def __new__(cls) -> Self:
        """Start with no pending start or stop."""
        self = super().__new__(cls)
        self._queued = deque()
        return self

    def upcoming(self, current: PlaybackSource) -> PlaybackSource:
        """Return the source the last queued start or stop leaves, else ``current``."""
        return self._queued[-1] if self._queued else current

    def admit(self, signal: ControlSignal, current: PlaybackSource) -> bool:
        """Record an admitted source change, or refuse a step that finds none on."""
        if isinstance(signal, (StepBack, StepForward)) and (
            self.upcoming(current).is_off
        ):
            return False
        if isinstance(signal, _SOURCE_CHANGES):
            self._queued.append(signal.leaves)
        return True

    def consume(self, signal: ControlSignal) -> None:
        """Forget the oldest queued source when its signal leaves the FIFO."""
        if isinstance(signal, _SOURCE_CHANGES):
            self._queued.popleft()
