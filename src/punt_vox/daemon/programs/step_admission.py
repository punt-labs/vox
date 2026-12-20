"""Project an active playback source for FIFO step admission."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.lifecycle_signal import TurnOff
from punt_vox.daemon.programs.playback_signal import StepBack, StepForward
from punt_vox.daemon.programs.select_signal import SwitchSelection

if TYPE_CHECKING:
    from punt_vox.daemon.programs.control_signal import ControlSignal
    from punt_vox.daemon.programs.source_projection import SourceProjection

__all__ = ["StepAdmission"]

_SOURCE_CHANGES = (SwitchSelection, TurnOff)


@final
class StepAdmission:
    """Keep only the start and stop projections of admitted commands."""

    __slots__ = ("_queued",)
    _queued: deque[SourceProjection]

    def __new__(cls) -> Self:
        """Start with no pending start or stop."""
        self = super().__new__(cls)
        self._queued = deque()
        return self

    @property
    def pending_locators(self) -> frozenset[str]:
        """Return the albums every queued, unapplied switch will play.

        A switch is posted before the writer applies it, so for that window
        the channel's source is still the old one. Every queued switch counts,
        not only the last: an earlier one still starts playing before a later
        one displaces it.
        """
        return frozenset[str]().union(*(p.locators for p in self._queued))

    def admit(self, signal: ControlSignal, *, active: bool) -> bool:
        """Record an admitted source change, or refuse a step projected off."""
        tail_active = self._queued[-1].is_active if self._queued else active
        if isinstance(signal, (StepBack, StepForward)) and not tail_active:
            return False
        if isinstance(signal, _SOURCE_CHANGES):
            self._queued.append(signal.projection)
        return True

    def consume(self, signal: ControlSignal) -> None:
        """Remove the oldest projection when its signal leaves the FIFO."""
        if isinstance(signal, _SOURCE_CHANGES):
            self._queued.popleft()
