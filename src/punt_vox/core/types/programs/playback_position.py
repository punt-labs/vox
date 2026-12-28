"""Where playback is in the playing Part: one reading, and the time since it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import final

__all__ = ["PlaybackPosition"]

_MS_PER_SECOND = 1000


@final
@dataclass(frozen=True, slots=True)
class PlaybackPosition:
    """One reading of the player, which a reader carries forward with ``at``.

    The player is read every few seconds, so a bar that moved only on a reading
    would jump. ``at`` works out the time in between from the same clock.
    """

    elapsed_ms: int  # how far into the Part the player was when it was read
    duration_ms: int | None  # the Part's length; None while the player has none
    advancing: bool  # False while paused, held by a call, or buffering
    measured_at: float  # time.monotonic() of the reading, in this process only

    def at(self, now: float) -> int:
        """Return the milliseconds played at *now*, within the Part.

        *now* is ``time.monotonic()``. A reading that is not advancing stays put.
        """
        since = max(0.0, now - self.measured_at) if self.advancing else 0.0
        elapsed = max(0, self.elapsed_ms + round(since * _MS_PER_SECOND))
        return elapsed if self.duration_ms is None else min(elapsed, self.duration_ms)
