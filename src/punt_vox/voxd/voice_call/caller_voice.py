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
    """Count consecutive loud chunks; enough of them is a person speaking."""

    __slots__ = ("_run",)
    _run: int

    def __new__(cls) -> Self:
        """Start having heard nothing."""
        self = super().__new__(cls)
        self._run = 0
        return self

    def talks_over(self, pcm: bytes, *, muted: bool) -> bool:
        """Return whether *pcm* completes a person's speech over the mute.

        Nobody is talking over a mute that is not in force, so the run starts
        again; a completed run is spent, so the next one counts afresh.
        """
        if not muted:
            self._run = 0
            return False
        self._run = (self._run + 1) * self._is_loud(pcm)  # silence ends the run
        if self._run < _VOICE_CHUNKS:
            return False
        self._run = 0
        return True

    @staticmethod
    def _is_loud(pcm: bytes) -> bool:
        """Return whether the chunk's RMS level is a voice's, not a room's."""
        samples = array("h", pcm[: len(pcm) - len(pcm) % 2])
        if not samples:
            return False
        return math.isqrt(sum(s * s for s in samples) // len(samples)) >= _VOICE_RMS
