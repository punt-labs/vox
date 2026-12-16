"""The playback host of this machine: its file player and its audio devices."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.audio_context import AudioContext, AudioFile
from punt_vox.voxd.conversation_mode.counted_output import CountedOutput
from punt_vox.voxd.conversation_mode.device_table import DeviceTable
from punt_vox.voxd.voice_agent.call_overrides import CallOverrides

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.voxd.pcm_device import OutputStreamFactory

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

    @property
    def output(self) -> OutputStreamFactory:
        """Return a factory that re-reads the table before each stream opens."""
        return CountedOutput(self._stream, self._table)

    @staticmethod
    def player_command(path: Path) -> list[str]:
        """Return this platform's argv for playing *path*."""
        return AudioFile.player_command(path)

    @staticmethod
    def environment() -> dict[str, str]:
        """Return this platform's audio diagnostics."""
        return AudioContext().snapshot()

    @staticmethod
    async def duration(path: Path) -> float | None:  # None: ffprobe failed.
        """Return the length of *path* in seconds, as ffprobe measures it."""
        return await AudioFile.duration(path)
