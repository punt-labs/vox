"""The playback host of this machine: its file player and its audio devices."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.audio_context import (
    audio_duration,
    audio_snapshot,
    player_command,
)
from punt_vox.daemon.conversation_mode.counted_output import CountedOutput
from punt_vox.daemon.conversation_mode.device_table import DeviceTable
from punt_vox.daemon.pcm_stream import PcmStreamSink
from punt_vox.daemon.voice_agent.call_overrides import CallOverrides

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.pcm_stream_factory import OutputStreamFactory


__all__ = ["SystemPlaybackHost"]


@final
class SystemPlaybackHost:
    """Play files with the platform's player and stream PCM on its devices.

    Every stream is opened through the device table, so it binds to the
    system's current default output and is counted while open.
    """

    __slots__ = ("_stream", "_table")
    _stream: OutputStreamFactory
    _table: DeviceTable

    def __new__(
        cls,
        output_stream: OutputStreamFactory | None = None,  # None: the default.
        table: DeviceTable | None = None,  # None: the process's shared table.
    ) -> Self:
        """Bind the PCM device and the table its streams are counted on.

        The default device is PortAudio, unless the test-only
        ``VOX_PCM_OUTPUT`` switch names the silent device; a device passed
        explicitly is kept whatever the switch says. The host is built once
        at daemon boot, so this is where every test-only call switch is
        validated.
        """
        self = super().__new__(cls)
        self._stream = CallOverrides.check(output_stream)
        self._table = table if table is not None else DeviceTable.shared()
        return self

    async def open_stream(self) -> PcmStreamSink:
        """Open a PCM sink on the table's current device, counted while open."""
        sink = PcmStreamSink(asyncio.get_running_loop())
        await sink.open(CountedOutput(self._stream, self._table))
        return sink

    @staticmethod
    def player_command(path: Path) -> list[str]:
        """Return this platform's argv for playing *path*."""
        return player_command(path)

    @staticmethod
    def environment() -> dict[str, str]:
        """Return this platform's audio diagnostics."""
        return audio_snapshot()

    @staticmethod
    async def duration(path: Path) -> float | None:  # None: ffprobe failed.
        """Return the length of *path* in seconds, as ffprobe measures it."""
        return await audio_duration(path)
