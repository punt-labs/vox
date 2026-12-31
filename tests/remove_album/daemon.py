"""A running daemon's music, driven through its wire handlers, for the remove tests."""

from __future__ import annotations

import asyncio
import contextlib
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Self, cast, final

from _waiting import until
from programs._mpv_fakes import FakePlayer

from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.programs.wiring import ProgramSubsystem

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.player import Player
    from punt_vox.daemon.programs.player_directory import PlayerDirectory
    from punt_vox.daemon.programs.producer import Producer
    from punt_vox.daemon.programs.service import ProgramService

__all__ = ["MusicDaemon", "running"]

_VARIATIONS = [f"variation {i}" for i in range(1, 13)]


@final
class _Engine:
    """A healthy playback engine whose player the test reads."""

    __slots__ = ("_player",)
    _player: FakePlayer

    def __new__(cls, player: FakePlayer) -> Self:
        self = super().__new__(cls)
        self._player = player
        return self

    def player(self, directory: PlayerDirectory) -> Player:
        return self._player

    # None: this engine is always healthy.
    @property
    def fault(self) -> None:
        return None

    # None: this engine never says how far playback is.
    def position_for(self, part: Part | None) -> None:
        return None

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        return None

    async def run(self) -> None:
        return None

    def begin_stop(self) -> None:
        return None


@final
class _Socket:
    """Keep the last frame a handler sends."""

    __slots__ = ("last",)
    last: dict[str, object]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.last = {}
        return self

    async def send_json(self, payload: dict[str, object]) -> None:
        self.last = payload


@final
class MusicDaemon:
    """The daemon's music as a client reaches it, plus what its player was told."""

    __slots__ = ("_root", "_subsystem", "player")
    _root: Path
    _subsystem: ProgramSubsystem
    player: FakePlayer

    def __new__(cls, root: Path, producer: Producer) -> Self:
        self = super().__new__(cls)
        self._root = root
        self.player = FakePlayer()
        self._subsystem = ProgramSubsystem(
            root, producer, _Engine(self.player), DaemonSettings
        )
        return self

    @property
    def service(self) -> ProgramService:
        return self._subsystem.service

    def start(self) -> list[asyncio.Task[None]]:
        """Start every job the daemon runs for the life of its music."""
        return [asyncio.create_task(job()) for job in self._subsystem.lifetime_jobs()]

    async def ask(self, wire_type: str, **fields: object) -> dict[str, object]:
        """Send one message to its handler and return the reply."""
        socket = _Socket()
        message = {"id": "1", **fields}
        handler = self._subsystem.handlers()[wire_type]
        await handler(message, cast("WebSocket", socket))
        return socket.last

    async def create(self, style: str) -> str:
        """Start making a twelve-track album; return its id."""
        reply = await self.ask(
            "program_create", style=style, base_prompt=style, variations=_VARIATIONS
        )
        return str(reply["album_id"])

    async def create_one(self, prompt: str) -> str:
        """Start making a one-track album; return its id."""
        reply = await self.ask("program_create", base_prompt=prompt)
        return str(reply["album_id"])

    async def play(self, album_id: str) -> None:
        """Play an album and wait until its first track is loaded."""
        loads = len(self.player.parts)
        await self.ask("program_play", program=album_id)
        await until(lambda: len(self.player.parts) > loads)

    async def remove(self, album_id: str) -> str:
        """Remove an album; return the type of the reply."""
        return str((await self.ask("program_remove", program=album_id))["type"])

    async def listed(self) -> dict[str, dict[str, object]]:
        """Return the rows ``music list`` shows, by album id."""
        reply = await self.ask("program_list")
        rows = cast("list[dict[str, object]]", reply["programs"])
        return {str(row["id"]): row for row in rows}

    def folders(self) -> list[str]:
        """Return the ids that end the folder names on disk, sorted."""
        return sorted(path.name.rpartition("-")[2] for path in self._root.iterdir())


@asynccontextmanager
async def running(root: Path, producer: Producer) -> AsyncGenerator[MusicDaemon]:
    """Run the daemon's music over *root*; stop every task it started after."""
    daemon = MusicDaemon(root, producer)
    jobs = daemon.start()
    try:
        yield daemon
    finally:
        daemon.service.creator.shutdown()
        for job in jobs:
            job.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await job
