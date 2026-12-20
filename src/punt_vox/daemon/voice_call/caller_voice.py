"""Tell a person talking from silence in the audio a loop mute holds back."""

from __future__ import annotations

import math
from array import array
from typing import Final, Self, final

__all__ = ["CallerVoice"]

# Speech into a microphone is far louder than a quiet room, and it lasts: a
# click or a cough is not a request. The echo that caused the loop is not told
# apart by this; only that someone is speaking while the caller is muted.
_VOICE_RMS: Final = 3000
_VOICE_CHUNKS: Final = 10  # 200 ms of 20 ms chunks


@final
class CallerVoice:
    """Hold the loud chunks a loop mute withholds; enough of them are a person.

    Known limit, by design: this separates speech from silence, not speech from
    the agent's own echo. A loud echo with nobody speaking also lifts the mute.
    That is bounded: the next three echoes in a row find the loop again and mute
    the caller again. Whether it behaves on a live microphone is not covered by
    an automated test; it needs a demo with a real room.
    """

    __slots__ = ("_run",)
    _run: list[bytes]

    def __new__(cls) -> Self:
        """Start having heard nothing."""
        self = super().__new__(cls)
        self._run = []
        return self

    def talks_over(self, pcm: bytes, *, muted: bool) -> tuple[bytes, ...]:
        """Return the chunks of a person's speech over the mute, once proven.

        The chunks that proved it come back together, the first included, so the
        agent hears the whole request. Until then, and while nothing is muted,
        the result is empty and quiet resets the count.
        """
        self._run = [*self._run, pcm] if muted and self._is_loud(pcm) else []
        return self._voiced()

    def _voiced(self) -> tuple[bytes, ...]:
        """Return the run and start a new one, once the run is long enough."""
        if len(self._run) < _VOICE_CHUNKS:
            return ()
        voiced, self._run = tuple(self._run), []
        return voiced

    @staticmethod
    def _is_loud(pcm: bytes) -> bool:
        """Return whether the chunk's RMS level is a voice's, not a room's."""
        samples = array("h", pcm[: len(pcm) - len(pcm) % 2])
        if not samples:
            return False
        return math.isqrt(sum(s * s for s in samples) // len(samples)) >= _VOICE_RMS
