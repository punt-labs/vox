"""The shape of a PCM output device: a stream, its callback, and what opens it.

These are interfaces only. The PortAudio device and the silent device are in
the adapter modules; the playback queue and its host name a device through
these types without importing either.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Buffer, Callable

__all__ = ["OutputCallback", "OutputStream", "OutputStreamFactory"]


class OutputStream(Protocol):
    """The slice of a PortAudio raw output stream the sink drives."""

    def start(self) -> None:
        """Begin invoking the callback."""
        ...

    def stop(self) -> None:
        """Stop after the device has played every block already pulled."""
        ...

    def abort(self) -> None:
        """Stop at once, discarding what the device has not yet played."""
        ...

    def close(self) -> None:
        """Release the device."""
        ...


type OutputCallback = Callable[[Buffer, int, object, object], None]


class OutputStreamFactory(Protocol):
    """Open a mono int16 output stream that pulls audio through *callback*.

    *finished_callback* runs on the device thread once the stream stops,
    whether voxd stopped it, the device went away, or *callback* raised
    ``StreamCompleted`` and the device played its last block.
    """

    def __call__(
        self,
        *,
        samplerate: int,
        blocksize: int,
        callback: OutputCallback,
        finished_callback: Callable[[], None],
    ) -> OutputStream:
        """Return an unstarted stream."""
        ...
