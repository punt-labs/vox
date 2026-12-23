"""Tests for the PortAudio output adapter the PCM sink drives in voxd."""

from __future__ import annotations

import asyncio
import sys
import threading
import types
from typing import TYPE_CHECKING, Self, cast, final

import pytest

from punt_vox.daemon.pcm_output import (
    DeviceCall,
    StreamCompleted,
    sounddevice_output_stream,
)
from punt_vox.daemon.pcm_stream_spec import StreamSpec
from punt_vox.daemon.sounddevice_import import IncompleteInstallError

if TYPE_CHECKING:
    from collections.abc import Buffer

    from punt_vox.daemon.pcm_device import OutputCallback


class FakeCallbackStopError(Exception):
    """sounddevice.CallbackStop."""


@final
class RecordingRawOutputStream:
    """Stand-in for ``sounddevice.RawOutputStream`` that keeps its arguments."""

    __slots__ = ("kwargs",)

    kwargs: dict[str, object]

    def __new__(cls, **kwargs: object) -> Self:
        self = super().__new__(cls)
        self.kwargs = kwargs
        return self


def _callback(_out: Buffer, _frames: int, _time: object, _status: object) -> None:
    """Output callback placeholder."""


def _finished() -> None:
    """Finished-callback placeholder."""


class TestSounddeviceOutputStream:
    def test_opens_a_low_latency_mono_int16_stream(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = types.ModuleType("sounddevice")
        fake.__dict__["RawOutputStream"] = RecordingRawOutputStream
        fake.__dict__["CallbackStop"] = FakeCallbackStopError
        monkeypatch.setitem(sys.modules, "sounddevice", fake)

        stream = sounddevice_output_stream(
            StreamSpec(
                samplerate=16_000,
                blocksize=320,
                callback=_callback,
                finished_callback=_finished,
            ),
        )

        kwargs = cast("RecordingRawOutputStream", stream).kwargs
        assert kwargs.pop("callback") is not None
        assert kwargs == {
            "samplerate": 16_000,
            "blocksize": 320,
            "channels": 1,
            "dtype": "int16",
            "latency": "low",
            "finished_callback": _finished,
        }

    def test_the_callback_runs_and_a_completed_stream_becomes_callback_stop(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = types.ModuleType("sounddevice")
        fake.__dict__["RawOutputStream"] = RecordingRawOutputStream
        fake.__dict__["CallbackStop"] = FakeCallbackStopError
        monkeypatch.setitem(sys.modules, "sounddevice", fake)
        blocks: list[int] = []

        def callback(_out: Buffer, frames: int, _time: object, _status: object) -> None:
            blocks.append(frames)
            if len(blocks) == 2:
                raise StreamCompleted

        stream = sounddevice_output_stream(
            StreamSpec(
                samplerate=16_000,
                blocksize=320,
                callback=callback,
                finished_callback=_finished,
            ),
        )
        wrapped = cast(
            "OutputCallback",
            cast("RecordingRawOutputStream", stream).kwargs["callback"],
        )
        wrapped(bytearray(640), 320, None, None)
        with pytest.raises(FakeCallbackStopError):
            wrapped(bytearray(640), 320, None, None)
        assert blocks == [320, 320]

    def test_missing_sounddevice_says_the_install_is_incomplete(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "sounddevice", None)

        with pytest.raises(IncompleteInstallError) as caught:
            sounddevice_output_stream(
                StreamSpec(
                    samplerate=16_000,
                    blocksize=320,
                    callback=_callback,
                    finished_callback=_finished,
                ),
            )
        assert isinstance(caught.value.__cause__, ImportError)
        message = str(caught.value)
        assert "the vox install is incomplete" in message
        assert "the sounddevice package is missing" in message
        assert "re-run install.sh" in message
        assert "punt-vox[call]" not in message

    def test_portaudio_that_will_not_load_says_the_install_is_incomplete(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delitem(sys.modules, "sounddevice", raising=False)
        monkeypatch.setattr(sys, "meta_path", [_RefusingSounddevice(), *sys.meta_path])

        with pytest.raises(IncompleteInstallError) as caught:
            sounddevice_output_stream(
                StreamSpec(
                    samplerate=16_000,
                    blocksize=320,
                    callback=_callback,
                    finished_callback=_finished,
                ),
            )
        assert isinstance(caught.value.__cause__, OSError)
        message = str(caught.value)
        assert "the PortAudio library is missing" in message
        assert "re-run install.sh" in message
        assert "libportaudio2" not in message


class _RefusingSounddevice:
    """A meta-path finder that fails ``import sounddevice`` as a missing PortAudio."""

    def find_spec(self, name: str, *_args: object) -> None:
        if name == "sounddevice":
            raise OSError("PortAudio library not found")


def _fail() -> None:
    msg = "device busy"
    raise OSError(msg)


class TestDeviceCall:
    async def test_returns_the_thread_result(self) -> None:
        call = await DeviceCall.run(sum, (1, 2, 3))
        assert call.result() == 6
        assert call.error() is None
        assert not call.cancelled

    async def test_keeps_the_thread_error(self) -> None:
        call = await DeviceCall.run(_fail)
        assert isinstance(call.error(), OSError)
        with pytest.raises(OSError, match="device busy"):
            call.result()

    async def test_waits_out_every_cancellation(self) -> None:
        release = threading.Event()
        finished = threading.Event()

        def blocking() -> str:
            release.wait(timeout=5)
            finished.set()
            return "released"

        running = asyncio.create_task(DeviceCall.run(blocking))
        for _ in range(3):
            await asyncio.sleep(0.01)
            running.cancel()
        await asyncio.sleep(0.01)
        assert not running.done(), "a cancel abandoned the device thread"
        release.set()
        call = await running
        assert finished.is_set()
        assert call.cancelled
        assert call.result() == "released"
