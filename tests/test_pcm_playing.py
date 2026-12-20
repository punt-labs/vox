"""Tests for :mod:`punt_vox.daemon.pcm_playing`.

The module holds only protocols. These tests drive the real sink the playback
host opens, typed as the protocols, so mypy and pyright prove the sink
satisfies them and the run proves the behavior each protocol member promises.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.conversation_mode.device_table import DeviceTable
from punt_vox.daemon.pcm_audio import BYTES_PER_FRAME, PCM_SAMPLE_RATE_HZ
from punt_vox.daemon.pcm_report import FlushReport
from punt_vox.daemon.pcm_silent import SilentOutputStream
from punt_vox.daemon.system_playback_host import SystemPlaybackHost

if TYPE_CHECKING:
    from punt_vox.daemon.pcm_playing import PcmStream, StreamOutcome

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


async def test_a_flushed_stream_plays_none_of_its_queued_audio() -> None:
    stream = await _open()
    stream.feed(_TENTH_SECOND * 10, starts_utterance=True)
    report = stream.flush()
    # The protocol leaves the flush result opaque; the sink reports what it dropped.
    assert isinstance(report, FlushReport)
    # A second was queued; at most one 20 ms block had left before the flush.
    assert report.dropped.ms >= 980.0
    # Long enough for ten device blocks: a flush that kept the queue plays them.
    await asyncio.sleep(0.2)
    await asyncio.wait_for(stream.wait(), timeout=5)
    await stream.close()
    # At most the block in flight when the flush landed, plus its fade block.
    assert stream.played.ms <= 40.0
    assert stream.note is None
