"""The real PortAudio output device a streaming PCM sink drives.

:class:`~punt_vox.daemon.pcm_stream.PcmStreamSink` talks to the device only
through the :mod:`punt_vox.daemon.pcm_device` interfaces, so tests inject an
in-memory device and voxd injects :func:`sounddevice_output_stream`.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.sounddevice_import import (
    IncompleteInstallError,
    SoundDeviceImport,
)

if TYPE_CHECKING:
    from collections.abc import Buffer, Callable

    from punt_vox.daemon.pcm_device import (
        OutputCallback,
        OutputStream,
        OutputStreamFactory,
    )

logger = logging.getLogger(__name__)

__all__ = [
    "DeviceCall",
    "OutputDeviceLostError",
    "OutputPreflight",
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
    with SoundDeviceImport():
        from sounddevice import CallbackStop, RawOutputStream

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
class OutputPreflight:
    """Check, before a call dials, that an output factory can open a stream."""

    __slots__ = ("_factory",)
    _factory: OutputStreamFactory

    def __new__(cls, factory: OutputStreamFactory) -> Self:
        """Bind the factory whose stream a call is about to open."""
        self = super().__new__(cls)
        self._factory = factory
        return self

    def require_loadable(self) -> None:
        """Load what the factory needs to open a stream, without opening one.

        :func:`sounddevice_output_stream` needs ``sounddevice`` and the PortAudio
        library; any other factory (the silent device, a test's) needs neither.

        Raises:
            IncompleteInstallError: When the sounddevice package or the PortAudio
                library cannot be loaded.
            OSError: When PortAudio loads but will not initialize: the host's
                device stack refused, which every caller answers as a refused
                device.
        """
        if self._factory is not sounddevice_output_stream:
            return
        # The import is a boundary. Once the library loads, sounddevice
        # initializes PortAudio and raises its own PortAudioError (an Exception,
        # not an OSError) when that fails, before the class can be named here.
        # The catch is broad for that reason, so the traceback goes to vox.log:
        # a cause other than the device stack is found there, not in the reply.
        try:
            with SoundDeviceImport():
                importlib.import_module("sounddevice")
        except IncompleteInstallError:
            raise
        except Exception as exc:
            error = OSError(f"PortAudio could not initialize: {exc}")
            logger.error("%s", error, exc_info=exc)
            raise error from exc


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
