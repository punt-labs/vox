"""Tests for :mod:`punt_vox.voxd.pcm_playing`.

The module holds only protocols. These tests drive the real sink the playback
host opens, typed as the protocols, so mypy and pyright prove the sink
satisfies them and the run proves the behavior each protocol member promises.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest

from punt_vox.voxd.conversation_mode.device_table import DeviceTable
from punt_vox.voxd.pcm_audio import BYTES_PER_FRAME, PCM_SAMPLE_RATE_HZ
from punt_vox.voxd.pcm_silent import SilentOutputStream
from punt_vox.voxd.system_playback_host import SystemPlaybackHost

if TYPE_CHECKING:
    from punt_vox.voxd.pcm_playing import PcmStream, StreamOutcome

_TENTH_SECOND = b"\x00" * (PCM_SAMPLE_RATE_HZ * BYTES_PER_FRAME // 10)


async def _open() -> PcmStream:
    host = SystemPlaybackHost(SilentOutputStream, DeviceTable())
    return await host.open_stream()


async def test_a_finished_stream_plays_out_and_reports_no_fault() -> None:
    stream = await _open()
    stream.feed(_TENTH_SECOND, starts_utterance=True)
    stream.finish()
    await asyncio.wait_for(stream.wait(), timeout=5)
    outcome: StreamOutcome = await stream.close()
    outcome.check_played_out()
    assert stream.played.ms == pytest.approx(100.0)
    assert stream.note is None


async def test_a_flushed_stream_stops_before_its_audio_plays_out() -> None:
    stream = await _open()
    stream.feed(_TENTH_SECOND * 10, starts_utterance=True)
    stream.flush()
    await asyncio.wait_for(stream.wait(), timeout=5)
    outcome: StreamOutcome = await stream.close()
    outcome.check_played_out()
    assert stream.played.ms < 1000.0
