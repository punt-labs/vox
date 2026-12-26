"""Tests for :mod:`punt_vox.daemon.system_playback_host`."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

from punt_vox.daemon.audio_context import audio_snapshot, player_command
from punt_vox.daemon.conversation_mode.device_table import DeviceTable
from punt_vox.daemon.pcm_output import sounddevice_output_stream
from punt_vox.daemon.pcm_silent import SilentOutputStream
from punt_vox.daemon.pcm_stream import PcmStreamSink
from punt_vox.daemon.system_playback_host import SystemPlaybackHost

if TYPE_CHECKING:
    import pytest

CLIP = Path("/scratch/clip.mp3")


def test_the_default_device_reads_the_env_var(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOX_PCM_OUTPUT", "silent")
    assert SystemPlaybackHost()._stream is SilentOutputStream


def test_an_explicit_device_is_kept_despite_the_env_var(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The switch replaces only the default device, never one the caller passed."""
    monkeypatch.setenv("VOX_PCM_OUTPUT", "silent")
    device = sounddevice_output_stream  # Not the device the switch names.
    assert device is not SilentOutputStream
    assert SystemPlaybackHost(device)._stream is device


def test_the_default_table_is_the_process_table() -> None:
    assert SystemPlaybackHost()._table is DeviceTable.shared()


async def test_an_opened_stream_is_counted_on_the_table_until_closed() -> None:
    table = DeviceTable()
    host = SystemPlaybackHost(SilentOutputStream, table)
    sink = await host.open_stream()
    assert isinstance(sink, PcmStreamSink)
    assert sink.phase == "streaming"
    assert table.open_streams == 1
    sink.flush()
    report = await sink.close()
    assert report.interrupted
    assert table.open_streams == 0


def test_the_player_command_is_the_platform_player() -> None:
    host = SystemPlaybackHost(SilentOutputStream, DeviceTable())
    assert host.player_command(CLIP) == player_command(CLIP)


def test_the_environment_is_the_platform_snapshot() -> None:
    host = SystemPlaybackHost(SilentOutputStream, DeviceTable())
    assert host.environment() == audio_snapshot()


def test_the_duration_is_measured_by_ffprobe(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = AsyncMock(return_value=2.5)
    monkeypatch.setattr("punt_vox.daemon.system_playback_host.audio_duration", probe)
    host = SystemPlaybackHost(SilentOutputStream, DeviceTable())
    assert asyncio.run(host.duration(CLIP)) == 2.5
    probe.assert_awaited_once_with(CLIP)


def test_an_unmeasurable_file_has_no_duration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "punt_vox.daemon.system_playback_host.audio_duration",
        AsyncMock(return_value=None),
    )
    host = SystemPlaybackHost(SilentOutputStream, DeviceTable())
    assert asyncio.run(host.duration(CLIP)) is None
