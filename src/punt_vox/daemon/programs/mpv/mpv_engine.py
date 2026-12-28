"""``MpvEngine`` -- the program service's playback engine over one mpv process."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.mpv.mpv_program_player import MpvProgramPlayer
from punt_vox.daemon.programs.mpv.mpv_supervisor import MpvSupervisor
from punt_vox.daemon.programs.sleeper import RealSleeper

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.types.programs.playback_fault import PlaybackFault
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.player_directory import PlayerDirectory
    from punt_vox.daemon.programs.sleeper import Sleeper

__all__ = ["MpvEngine"]


@final
class MpvEngine:
    """The one persistent mpv process and the player that drives it.

    The supervisor owns the process lifecycle; the player issues every command
    on whatever connection the supervisor holds.
    """

    __slots__ = ("_supervisor",)
    _supervisor: MpvSupervisor

    def __new__(cls, socket: Path, sleeper: Sleeper) -> Self:
        """Create an engine for mpv at *socket*; nothing starts until :meth:`run`."""
        self = super().__new__(cls)
        self._supervisor = MpvSupervisor(socket, sleeper)
        return self

    @classmethod
    def production(cls, socket: Path) -> Self:
        """Return the daemon's engine: mpv at *socket*, backing off in real time."""
        return cls(socket, RealSleeper())

    def player(self, directory: PlayerDirectory) -> MpvProgramPlayer:
        """Return the player that loads the parts *directory* locates."""
        return MpvProgramPlayer(self._supervisor, directory)

    # None is the documented "healthy" contract.
    @property
    def fault(self) -> PlaybackFault | None:
        """Return the mpv process's standing fault, or ``None`` when healthy."""
        return self._supervisor.fault

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the signal fired when the process's fault changes."""
        self._supervisor.attach_change_signal(changes)

    async def run(self) -> None:
        """Supervise mpv until cancelled."""
        await self._supervisor.run()

    def begin_stop(self) -> None:
        """Start no further mpv while the daemon stops."""
        self._supervisor.begin_stop()

    def __repr__(self) -> str:
        return f"MpvEngine({self._supervisor!r})"
