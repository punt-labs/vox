"""One open stream of agent audio, as the playback queue and the speaker see it.

These are interfaces only. :class:`~punt_vox.daemon.pcm_stream.PcmStreamSink` in
the adapter ring implements them; the playback queue hands a stream to its
caller and closes it without importing the sink.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from punt_vox.daemon.pcm_audio import PcmDuration

__all__ = ["PcmStream", "StreamOutcome"]


class StreamOutcome(Protocol):
    """How a closed PCM stream ended."""

    def check_played_out(self) -> None:
        """Raise if the stream ended naturally but the device never confirmed it."""
        ...


class PcmStream(Protocol):
    """One open, playing stream of agent audio on the output device."""

    @property
    def note(self) -> str | None:  # None: the stream closed without degradation.
        """Return a non-fatal degradation of the closed stream."""
        ...

    @property
    def played(self) -> PcmDuration:
        """Return how much audio the device has pulled so far."""
        ...

    def feed(self, pcm: bytes, *, starts_utterance: bool = False) -> None:
        """Queue one chunk; *starts_utterance* marks where an utterance begins."""
        ...

    def flush(self) -> object:
        """Discard all pending audio now; the result describes what was dropped."""
        ...

    def finish(self) -> None:
        """Mark the response complete: no more audio follows."""
        ...

    async def wait(self) -> None:
        """Return once the audio played out, or the stream was flushed or closed."""
        ...

    async def close(self) -> StreamOutcome:
        """Release the device and report how the stream ended."""
        ...
