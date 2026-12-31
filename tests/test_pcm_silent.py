"""The silent output device drives a real PCM sink without a sound card."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.pcm_audio import PCM_SAMPLE_RATE_HZ
from punt_vox.daemon.pcm_output import OutputDeviceLostError
from punt_vox.daemon.pcm_silent import SilentOutputStream
from punt_vox.daemon.pcm_stream import PcmStreamSink
from punt_vox.daemon.pcm_stream_spec import StreamSpec

if TYPE_CHECKING:
    from collections.abc import Buffer


def _ms(ms: int) -> bytes:
    return b"\x01\x00" * (PCM_SAMPLE_RATE_HZ * ms // 1000)


async def test_fed_audio_plays_out_in_real_time() -> None:
    sink = PcmStreamSink(asyncio.get_running_loop())
    await sink.open(SilentOutputStream)
    sink.feed(_ms(100))
    sink.finish()
    async with asyncio.timeout(2):
        await sink.wait()
    report = await sink.close()
    assert report.played.ms == 100
    assert report.dropped.ms == 0
    assert not report.interrupted
    assert not report.device_lost


async def test_a_flush_drops_what_has_not_played_yet() -> None:
    sink = PcmStreamSink(asyncio.get_running_loop())
    await sink.open(SilentOutputStream)
    try:
        sink.feed(_ms(2000))
        # The first callback can pull silence before feed; wait for actual audio.
        async with asyncio.timeout(2):
            while sink.played.ms == 0:
                await asyncio.sleep(0.005)
        sink.flush()
    finally:
        report = await sink.close()
    assert report.interrupted
    assert 0 < report.played.ms < 1000
    assert report.dropped.ms + report.played.ms == 2000


async def test_closing_an_idle_sink_stops_the_device_thread() -> None:
    sink = PcmStreamSink(asyncio.get_running_loop())
    await sink.open(SilentOutputStream)
    report = await sink.close()
    assert report.played.ms == 0
    assert not report.device_lost


def _crashing_device(
    spec: StreamSpec,
) -> SilentOutputStream:
    """Open the silent device on a callback that raises on its first block."""

    def boom(_out: Buffer, _frames: int, _time: object, _status: object) -> None:
        msg = "the sink's callback crashed"
        raise ValueError(msg)

    return SilentOutputStream(
        StreamSpec(
            samplerate=spec.samplerate,
            blocksize=spec.blocksize,
            callback=boom,
            finished_callback=spec.finished_callback,
        ),
    )


async def test_a_crashing_callback_stops_the_device_and_fails_the_wait(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A callback error ends the stream as PortAudio's would: wait() raises."""
    sink = PcmStreamSink(asyncio.get_running_loop())
    with caplog.at_level("ERROR", logger="punt_vox.daemon.pcm_silent"):
        await sink.open(_crashing_device)
        with pytest.raises(OutputDeviceLostError):
            async with asyncio.timeout(2):
                await sink.wait()
    report = await sink.close()
    assert report.device_lost
    assert "the sink's callback crashed" in caplog.text
