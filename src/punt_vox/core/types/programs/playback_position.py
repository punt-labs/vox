"""Where playback is in the playing Part: one reading, and the time since it."""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.core.types.programs.wire import JsonObject

__all__ = ["PlaybackPosition", "clock_time"]

_MS_PER_SECOND = 1000


def clock_time(seconds: int) -> str:
    """Return *seconds* as ``m:ss``, or ``h:mm:ss`` from an hour on."""
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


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
    speed: float = 1.0  # seconds of the recording heard in one second

    def at(self, now: float) -> int:
        """Return the milliseconds into the recording at *now*, within the Part.

        *now* is ``time.monotonic()``. A reading that is not advancing stays put.
        """
        since = max(0.0, now - self.measured_at) if self.advancing else 0.0
        moved = round(since * self.speed * _MS_PER_SECOND)
        elapsed = max(0, self.elapsed_ms + moved)
        return elapsed if self.duration_ms is None else min(elapsed, self.duration_ms)

    def held(self, now: float) -> Self:
        """Return the position stopped where it is at *now*."""
        return replace(self, elapsed_ms=self.at(now), advancing=False, measured_at=now)

    def moved(self, by_ms: int, last_ms: int, now: float) -> Self:
        """Return the position *by_ms* from where it is at *now*, up to *last_ms*."""
        target = max(0, min(self.at(now) + by_ms, last_ms))
        return replace(self, elapsed_ms=target, measured_at=now)

    def at_speed(self, speed: float, now: float) -> Self:
        """Return the position that goes on from where it is at *now* at *speed*."""
        return replace(self, elapsed_ms=self.at(now), measured_at=now, speed=speed)

    def runs_like(self, other: Self) -> bool:
        """Return whether both move alike, in a Part of the same length."""
        moves_alike = (self.advancing, self.speed) == (other.advancing, other.speed)
        return moves_alike and self.duration_ms == other.duration_ms

    def clock(self, now: float) -> str:
        """Return the position at *now* for people, ``1:12 of 3:15``.

        A length that is not known is left out.
        """
        elapsed = clock_time(self.at(now) // _MS_PER_SECOND)
        if self.duration_ms is None:
            return elapsed
        return f"{elapsed} of {clock_time(round(self.duration_ms / _MS_PER_SECOND))}"

    def to_dict(self) -> dict[str, object]:
        """Return the JSON object form, carried forward to this moment.

        The moment of the reading stays behind: another process, or another host,
        has another monotonic clock.
        """
        return {
            "elapsed_ms": self.at(time.monotonic()),
            "duration_ms": self.duration_ms,
            "advancing": self.advancing,
            "speed": self.speed,
        }

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Build a position from a wire object, as read at this moment.

        Raises:
            ValueError: If a supplied wire field is missing, malformed, or has the wrong
                type.
        """
        return cls(
            elapsed_ms=obj.require_int("elapsed_ms"),
            duration_ms=obj.opt_int("duration_ms"),
            advancing=obj.require_bool("advancing"),
            measured_at=time.monotonic(),
            speed=obj.require_number("speed"),
        )
