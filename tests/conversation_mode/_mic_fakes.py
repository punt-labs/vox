"""A fake PortAudio input stream for :mod:`.mic_audio_source`.

No real audio hardware, no ``sounddevice`` C extension calls -- the
callback :class:`MicAudioSource` registers is invoked directly by
:meth:`FakeInputStream.feed`, the same way a real PortAudio callback thread
would invoke it, but synchronously and under the test's control.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.conversation_mode.device_pair import DevicePair
from punt_vox.daemon.conversation_mode.input_device import InputDevice
from punt_vox.daemon.conversation_mode.input_request import InputRequest
from punt_vox.daemon.conversation_mode.output_device import OutputDevice

__all__ = [
    "FAKE_DEVICE",
    "FAKE_OUTPUT",
    "FakeBackend",
    "FakeCallbackFlags",
    "FakeInputStream",
    "FakePortAudioError",
    "fake_sounddevice",
]

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    import pytest
    from sounddevice import DeviceInfo

FAKE_DEVICE = InputDevice("Fake Microphone", 48_000.0)
FAKE_OUTPUT = OutputDevice("Fake Speakers", 44_100.0)


@final
class FakeCallbackFlags:
    """Stand-in for :class:`sounddevice.CallbackFlags`."""

    __slots__ = ("_input_overflow",)
    _input_overflow: bool

    def __new__(cls, *, input_overflow: bool = False) -> Self:
        self = super().__new__(cls)
        self._input_overflow = input_overflow
        return self

    @property
    def input_overflow(self) -> bool:
        return self._input_overflow


@final
class FakeInputStream:
    """Records construction kwargs; :meth:`feed` drives the registered callback."""

    __slots__ = (
        "_callback",
        "_close_error",
        "_closed",
        "_kwargs",
        "_start_error",
        "_started",
        "_stop_error",
        "_stopped",
    )
    _callback: object
    _kwargs: dict[str, object]
    _closed: bool
    _started: bool
    _stopped: bool
    _start_error: Exception | None  # None: the stream starts; else raised on entry.
    _stop_error: Exception | None  # None: stop succeeds; else raised when not ignored.
    _close_error: (
        Exception | None
    )  # None: close succeeds; else raised when not ignored.

    def __new__(cls, **kwargs: object) -> Self:
        self = super().__new__(cls)
        self._kwargs = kwargs
        self._callback = kwargs["callback"]
        self._closed = self._started = self._stopped = False
        self._start_error = self._stop_error = self._close_error = None
        return self

    @classmethod
    def failing_teardown(
        cls,
        kwargs: Mapping[str, object],
        *,
        stop_error: Exception | None = None,  # None: stop succeeds.
        close_error: Exception | None = None,  # None: close succeeds.
    ) -> Self:
        """A stream, built from *kwargs*, whose stop or close fails as PortAudio's can.

        ``sounddevice`` suppresses these by default (``ignore_errors=True``),
        so the errors surface only to a caller that asks to see them.
        """
        self = cls(**kwargs)
        self._stop_error = stop_error
        self._close_error = close_error
        return self

    @classmethod
    def unstartable(cls, error: Exception, **kwargs: object) -> Self:
        """A stream PortAudio constructs but cannot start, as sounddevice behaves.

        ``sounddevice`` opens the native stream in the constructor and starts
        it on entry; this fake raises ``error`` from ``__enter__`` so a test
        can prove the adapter converts and closes it.
        """
        self = cls(**kwargs)
        self._start_error = error
        return self

    @property
    def closed(self) -> bool:
        """Return whether the stream was closed -- the device was released."""
        return self._closed

    @property
    def started(self) -> bool:
        """Return whether the stream was entered -- PortAudio told to start it."""
        return self._started

    @property
    def stopped(self) -> bool:
        """Return whether the stream was stopped before it was closed."""
        return self._stopped

    @property
    def kwargs(self) -> dict[str, object]:
        """Return the keyword arguments the factory was constructed with."""
        return dict(self._kwargs)

    def feed(self, pcm: bytes, *, input_overflow: bool = False) -> None:
        """Invoke the registered callback with *pcm*, as PortAudio's thread would."""
        callback = self._callback
        assert callable(callback)
        flags = FakeCallbackFlags(input_overflow=input_overflow)
        callback(pcm, len(pcm) // 2, None, flags)

    def __enter__(self) -> Self:
        """Start the stream; the adapter enters it, as ``sounddevice`` requires."""
        if self._start_error is not None:
            raise self._start_error
        self._started = True
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Leave as sounddevice does: stop then close, both errors ignored."""
        self.stop()
        self.close()

    def stop(self, ignore_errors: bool = True) -> None:
        """Stop the capture; a configured failure surfaces only when asked for."""
        self._stopped = True
        if self._stop_error is not None and not ignore_errors:
            raise self._stop_error

    def close(self, ignore_errors: bool = True) -> None:
        """Release the device, started or not; idempotent like the real one."""
        self._closed = True
        if self._close_error is not None and not ignore_errors:
            raise self._close_error


@final
class FakeBackend:
    """A capture backend that reports :data:`FAKE_DEVICE` and records streams.

    ``created`` accumulates streams in construction order, so a test can
    reach the most recent one to :meth:`~FakeInputStream.feed` it once the
    generator under test has reached its first ``await``.
    """

    __slots__ = ("_created", "_open")
    _created: list[FakeInputStream]
    _open: Callable[..., FakeInputStream]

    def __new__(
        cls,
        created: list[FakeInputStream] | None = None,  # None: a private list.
        *,
        open_stream: Callable[..., FakeInputStream] | None = None,  # None: a fake.
    ) -> Self:
        self = super().__new__(cls)
        self._created = created if created is not None else []
        self._open = open_stream if open_stream is not None else FakeInputStream
        return self

    @property
    def created(self) -> list[FakeInputStream]:
        """Return the streams opened so far, oldest first."""
        return self._created

    def device(self) -> InputDevice:
        return FAKE_DEVICE

    def devices(self) -> DevicePair:
        return DevicePair(FAKE_DEVICE, FAKE_OUTPUT)

    def open(self, device: InputDevice, request: InputRequest) -> FakeInputStream:
        assert device == FAKE_DEVICE, device
        return self.raw_input_stream(
            samplerate=request.samplerate,
            blocksize=request.blocksize,
            callback=request.callback,
        )

    def raw_input_stream(self, **kwargs: object) -> FakeInputStream:
        """Stand in for ``sounddevice.RawInputStream``: construct and record."""
        stream = self._open(**kwargs)
        self._created.append(stream)
        return stream


class FakePortAudioError(Exception):
    """Stand-in for :class:`sounddevice.PortAudioError`."""


def fake_sounddevice(
    monkeypatch: pytest.MonkeyPatch,
    backend: FakeBackend | None = None,  # None: a backend that opens fake streams.
) -> FakeBackend:
    """Install a ``sounddevice`` module whose streams are ``backend``'s fakes."""
    backend = backend if backend is not None else FakeBackend()

    devices: list[DeviceInfo] = [
        {
            "name": FAKE_DEVICE.name,
            "index": 0,
            "default_samplerate": FAKE_DEVICE.default_samplerate_hz,
        },
        {
            "name": FAKE_OUTPUT.name,
            "index": 1,
            "default_samplerate": FAKE_OUTPUT.default_samplerate_hz,
        },
    ]

    def query_devices(
        kind: str | int | None = None,
    ) -> DeviceInfo | list[DeviceInfo]:
        if kind is None:
            return devices
        if isinstance(kind, int):
            return devices[kind]
        return devices[1] if kind == "output" else devices[0]

    def reenumerate() -> None:  # The fake's table is fixed; nothing to re-read.
        pass

    module = SimpleNamespace(
        RawInputStream=backend.raw_input_stream,
        PortAudioError=FakePortAudioError,
        query_devices=query_devices,
        _terminate=reenumerate,
        _initialize=reenumerate,
    )
    monkeypatch.setitem(sys.modules, "sounddevice", module)
    return backend
