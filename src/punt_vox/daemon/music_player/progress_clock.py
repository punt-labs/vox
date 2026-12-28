"""``ProgressClock`` -- say when the time shown under the progress bar changes."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.types.programs.playback_position import PlaybackPosition

__all__ = ["ProgressClock"]

_MS_PER_SECOND: Final = 1000
# Wake this much after a second has begun, never just before it.
_LATE_SECONDS: Final = 0.01


@final
class ProgressClock:
    """Call ``tick`` each time the followed position reaches another whole second.

    A position that stands still, or has reached the end of its track, never ticks:
    whoever learns of a new one passes it to :meth:`follow`. Every method runs on the
    event loop.
    """

    __slots__ = ("_tick", "_waiting")
    _tick: Callable[[], None]
    # PY-TS-14: ``None`` while no tick is due.
    _waiting: asyncio.TimerHandle | None

    def __new__(cls, tick: Callable[[], None]) -> Self:
        """Create a clock that follows nothing yet."""
        self = super().__new__(cls)
        self._tick = tick
        self._waiting = None
        return self

    # None: nothing plays, or nobody knows where in the track playback is.
    def follow(self, position: PlaybackPosition | None) -> None:
        """Tick for ``position`` from now on, and no more for the one before."""
        if self._waiting is not None:
            self._waiting.cancel()
            self._waiting = None
        if position is None:
            return
        delay = self.wait_until_next(position, time.monotonic())
        if delay is not None:
            loop = asyncio.get_running_loop()
            self._waiting = loop.call_later(delay, self._strike, position)

    # None: the position never reaches another second.
    @staticmethod
    def wait_until_next(position: PlaybackPosition, now: float) -> float | None:
        """Return the seconds from ``now`` to just after the next whole second played.

        ``None`` for a position that stands still or is at the end of its track.
        """
        elapsed, length = position.at(now), position.duration_ms
        if not position.advancing or (length is not None and elapsed >= length):
            return None
        left = _MS_PER_SECOND - elapsed % _MS_PER_SECOND
        return left / _MS_PER_SECOND + _LATE_SECONDS

    def _strike(self, position: PlaybackPosition) -> None:
        """Arrange the next tick first: the owner may follow another position."""
        self.follow(position)
        self._tick()
