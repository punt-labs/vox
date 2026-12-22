"""Watch the first seconds of microphone audio for a dead capture."""

from __future__ import annotations

import asyncio
import logging
from array import array
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.voice_call.capture_level import CaptureLevel

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator

    from punt_vox.daemon.conversation_mode.audio_chunk import AudioChunk
    from punt_vox.daemon.voice_call.echo_control import EchoControl

__all__ = ["CaptureProbe"]

logger = logging.getLogger(__name__)

_SILENCE_LIMIT_S: Final = 3.0  # All-zero samples this long means no capture.
_REMEDIES: Final = (
    "On macOS, allow the microphone for the daemon's process under System "
    "Settings > Privacy & Security > Microphone, or run voxd from a terminal "
    "that already holds the microphone grant"
)
_NO_SIGNAL: Final = (
    "no microphone signal: the microphone delivered only silence for "
    f"{_SILENCE_LIMIT_S:.0f} seconds. {_REMEDIES}"
)
_NO_AUDIO: Final = (
    "no microphone signal: the microphone delivered no audio for "
    f"{_SILENCE_LIMIT_S:.0f} seconds. {_REMEDIES}"
)


@final
class CaptureProbe:
    """Fail a microphone capture that delivers only zeros, and report its level.

    macOS returns all-zero samples, and no error, when the microphone is denied
    to the capturing process; PortAudio cannot tell. The probe logs the level
    of the first second and raises once the stream has been all zeros for
    :data:`_SILENCE_LIMIT_S`. It is inert once that limit has passed.
    """

    __slots__ = ("_heard", "_level", "_seen_s", "_waited_s")
    _heard: bool
    _seen_s: float
    # Time spent waiting for blocks: a budget only until signal is heard.
    _waited_s: float
    _level: CaptureLevel

    def __new__(cls, echo_control: EchoControl) -> Self:
        """Start a probe that has heard nothing yet, for the declared echo control."""
        self = super().__new__(cls)
        self._heard, self._seen_s, self._waited_s = False, 0.0, 0.0
        self._level = CaptureLevel(echo_control)
        return self

    async def watch(self, chunks: AsyncGenerator[AudioChunk]) -> AsyncIterator[bytes]:
        """Forward each captured block's PCM, failing a capture that stays silent.

        A stream that opens but never calls back is as dead as one that
        delivers zeros, so every wait for a block is bounded by the same limit.
        Until signal is heard the limit is also a budget on the total time
        spent waiting for blocks: a source trickling one silent block just
        inside each wait would otherwise never trip the per-block limit, and
        its nominal block durations would take minutes to add up to the
        silence limit. Only time inside a wait counts; time the consumer
        spends away between pulls, such as a slow send of the previous block,
        says nothing about the microphone. The source is closed on the way
        out, however the watch ends, so the device is released by the probe
        and not later by garbage collection.

        Raises:
            ValueError: When the first seconds hold only zero samples, or a
                block does not arrive within the limit.
        """
        try:
            while (chunk := await self._next(chunks)) is not None:
                self.observe(chunk)
                yield chunk.pcm
        finally:
            await chunks.aclose()

    async def _next(self, chunks: AsyncIterator[AudioChunk]) -> AudioChunk | None:
        """Return the next block within the limit; None once the stream ends."""
        wait = _SILENCE_LIMIT_S
        if not self._heard:  # The waiting budget binds until signal is heard.
            wait = min(wait, _SILENCE_LIMIT_S - self._waited_s)
        started = asyncio.get_running_loop().time()
        try:
            return await asyncio.wait_for(anext(chunks), max(wait, 0.0))
        except StopAsyncIteration:
            return None
        except TimeoutError:
            message = _NO_SIGNAL if self._seen_s and not self._heard else _NO_AUDIO
            logger.warning(message)
            raise ValueError(message) from None
        finally:
            self._waited_s += asyncio.get_running_loop().time() - started

    def observe(self, chunk: AudioChunk) -> None:
        """Account for one captured block.

        Raises:
            ValueError: When the capture has been silent for the whole limit.
        """
        if self._seen_s >= _SILENCE_LIMIT_S:
            return
        pcm, duration_s = chunk.pcm, chunk.duration_s
        samples = array("h", pcm[: len(pcm) - len(pcm) % 2])
        self._seen_s += duration_s
        self._heard = self._heard or any(samples)
        self._level.measure(samples, self._seen_s - duration_s, self._seen_s)
        if not self._heard and self._seen_s >= _SILENCE_LIMIT_S:
            logger.warning(_NO_SIGNAL)
            raise ValueError(_NO_SIGNAL)
