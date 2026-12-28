"""``MpvEngine`` -- the program service's playback engine over one mpv process."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.mpv.mpv_program_player import MpvProgramPlayer
from punt_vox.daemon.programs.mpv.mpv_supervisor import MpvSupervisor
from punt_vox.daemon.programs.mpv.position_reader import PositionReader
from punt_vox.daemon.programs.sleeper import RealSleeper

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.types.programs.playback_fault import PlaybackFault
    from punt_vox.core.types.programs.playback_position import PlaybackPosition
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.player_directory import PlayerDirectory
    from punt_vox.daemon.programs.sleeper import Sleeper

__all__ = ["MpvEngine"]


@final
class MpvEngine:
    """The one persistent mpv process and the player that drives it.

    The supervisor owns the process lifecycle; the player issues every command
    on whatever connection the supervisor holds; the position reader asks mpv how
    far into the part it is.
    """

    __slots__ = ("_position", "_supervisor")
    _supervisor: MpvSupervisor
    _position: PositionReader

    def __new__(cls, socket: Path, sleeper: Sleeper) -> Self:
        """Create an engine for mpv at *socket*; nothing starts until :meth:`run`."""
        self = super().__new__(cls)
        self._supervisor = MpvSupervisor(socket, sleeper)
        self._position = PositionReader()
        return self

    @classmethod
    def production(cls, socket: Path) -> Self:
        """Return the daemon's engine: mpv at *socket*, backing off in real time."""
        return cls(socket, RealSleeper())

    def player(self, directory: PlayerDirectory) -> MpvProgramPlayer:
        """Return the player that loads the parts *directory* locates."""
        return MpvProgramPlayer(self._supervisor, directory, self._position)

    # None is the documented "healthy" contract.
    @property
    def fault(self) -> PlaybackFault | None:
        """Return the mpv process's standing fault, or ``None`` when healthy."""
        return self._supervisor.fault

    # None is the documented "nothing is known" contract.
    def position_for(self, part: Part | None) -> PlaybackPosition | None:
        """Return how far into *part* mpv is, or ``None`` unless it has it loaded."""
        return self._position.position_for(part)

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the signal fired when the process's fault or the position changes.

        The clock alone moving the position on is not such a change.
        """
        self._supervisor.attach_change_signal(changes)
        self._position.attach_change_signal(changes)

    async def run(self) -> None:
        """Supervise mpv and read its position until cancelled."""
        reading = asyncio.create_task(self._position.run())
        try:
            await self._supervisor.run()
        finally:
            reading.cancel()
            await asyncio.wait({reading})

    def begin_stop(self) -> None:
        """Start no further mpv while the daemon stops."""
        self._supervisor.begin_stop()

    def __repr__(self) -> str:
        return f"MpvEngine({self._supervisor!r})"
