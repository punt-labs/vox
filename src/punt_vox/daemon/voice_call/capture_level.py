"""The level of a microphone capture's first second, logged once, and checked."""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.conversation_mode.audio_chunk import AudioChunk
    from punt_vox.daemon.voice_call.echo_control import EchoControl

__all__ = ["CaptureLevel"]

logger = logging.getLogger(__name__)

_WINDOW_S: Final = 1.0  # Report the capture level once, over this much audio.
# A headset microphone in a quiet room, with the agent not yet speaking, sits
# far below this (about -24 dBFS); a speaker bleeding into the microphone does not.
_HEADSET_RMS_LIMIT: Final = 2000


@final
class CaptureLevel:
    """Fold the first second of samples into a peak and an RMS, then log them.

    A declared headset keeps the agent's voice out of the microphone, so a
    loud first second contradicts it: the speaker is feeding the microphone.
    """

    __slots__ = ("_echo_control", "_elapsed_s", "_peak", "_samples", "_squares")
    _echo_control: EchoControl
    _elapsed_s: float
    _peak: int
    _squares: int
    _samples: int

    def __new__(cls, echo_control: EchoControl) -> Self:
        """Start a meter that has measured nothing, for the declared echo control."""
        self = super().__new__(cls)
        self._echo_control = echo_control
        self._peak, self._squares, self._samples = 0, 0, 0
        self._elapsed_s = 0.0
        return self

    def measure(self, chunk: AudioChunk) -> None:
        """Fold the next block of the capture; log once the first second is in."""
        window_start_s = self._elapsed_s
        self._elapsed_s += chunk.duration_s
        if window_start_s >= _WINDOW_S:
            return
        samples = chunk.samples()
        self._samples += len(samples)
        self._peak = max(self._peak, max(map(abs, samples), default=0))
        self._squares += sum(sample * sample for sample in samples)
        if self._elapsed_s >= _WINDOW_S:
            self._report()

    def _report(self) -> None:
        """Log the level, and a headset the level contradicts."""
        rms = math.isqrt(self._squares // self._samples) if self._samples else 0
        logger.info(
            "Call capture level over the first second: peak %d, rms %d",
            self._peak,
            rms,
        )
        if self._echo_control == "headset" and rms >= _HEADSET_RMS_LIMIT:
            logger.warning(
                "Call declared a headset, but the first second of capture "
                "is loud (peak %d, rms %d): the speaker may be feeding the "
                "microphone",
                self._peak,
                rms,
            )
