"""The output device a streaming PCM sink drives, and the real PortAudio one.

:class:`~punt_vox.voxd.pcm_stream.PcmStreamSink` talks to the device only
through :class:`OutputStream`, opened by an :class:`OutputStreamFactory`, so
tests inject an in-memory device and voxd injects
:func:`sounddevice_output_stream`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Buffer, Callable
from typing import Protocol, Self, final

from punt_vox.install_incomplete import IncompleteInstall

__all__ = [
    "DeviceCall",
    "OutputCallback",
    "OutputDeviceLostError",
    "OutputStream",
    "OutputStreamFactory",
    "StreamCompleted",
    "sounddevice_output_stream",
]


class OutputDeviceLostError(RuntimeError):
    """The output device stopped before the stream ended."""


class StreamCompleted(BaseException):
    """Raised by the callback after the block that ends the stream.

    The device plays what it holds, then reports the stream finished through
    ``finished_callback``: a completion signal that needs no blocking call.
    """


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
    :class:`StreamCompleted` and the device played its last block.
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


def sounddevice_output_stream(
    *,
    samplerate: int,
    blocksize: int,
    callback: OutputCallback,
    finished_callback: Callable[[], None],
) -> OutputStream:
    """Open the default PortAudio output device.

    Imports ``sounddevice`` here, not at module scope, so a ``voxd`` whose
    install lacks it or the PortAudio library still starts; the stream that
    needs them names the missing part.
    """
    try:
        from sounddevice import CallbackStop, RawOutputStream
    except ImportError as exc:
        raise RuntimeError(str(IncompleteInstall.sounddevice())) from exc
    except OSError as exc:  # sounddevice could not load the PortAudio library
        raise RuntimeError(str(IncompleteInstall.portaudio())) from exc

    def completing(outdata: Buffer, frames: int, time: object, status: object) -> None:
        # CallbackStop is PortAudio's paComplete: play the buffers already
        # queued, then finish and call finished_callback.
        try:
            callback(outdata, frames, time, status)
        except StreamCompleted:
            raise CallbackStop from None

    return RawOutputStream(
        samplerate=samplerate,
        blocksize=blocksize,
        channels=1,
        dtype="int16",
        latency="low",
        callback=completing,
        finished_callback=finished_callback,
    )


@final
class DeviceCall[T]:
    """One blocking device call, run in a worker thread and never abandoned.

    A device call cannot stop half-way: the caller holds the playback mutex,
    and freeing it early would let other audio open the device too. So
    :meth:`run` defers every cancellation until the thread returns, and
    records whether the caller was cancelled meanwhile.
    """

    __slots__ = ("_cancelled", "_task")

    _task: asyncio.Future[T]
    _cancelled: bool

    def __new__(cls, task: asyncio.Future[T], *, cancelled: bool) -> Self:
        """Wrap a finished worker-thread task."""
        self = super().__new__(cls)
        self._task = task
        self._cancelled = cancelled
        return self

    @staticmethod
    async def run[**P, R](
        func: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs
    ) -> DeviceCall[R]:
        """Run *func* in a worker thread and wait for it through cancellation."""
        task = asyncio.ensure_future(asyncio.to_thread(func, *args, **kwargs))
        cancelled = False
        while not task.done():
            try:
                await asyncio.wait((task,))
            except asyncio.CancelledError:
                cancelled = True
        if task.cancelled():
            raise asyncio.CancelledError
        return DeviceCall(task, cancelled=cancelled)

    @property
    def cancelled(self) -> bool:
        """Whether the caller was cancelled while the call ran."""
        return self._cancelled

    def error(self) -> BaseException | None:
        """Return the exception the call raised, if any."""
        return self._task.exception()

    def result(self) -> T:
        """Return the call's value, re-raising its exception."""
        return self._task.result()
