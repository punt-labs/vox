"""A real service, loop and channel over a player the test controls."""

from __future__ import annotations

import asyncio
import contextlib
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.service import ProgramService

from ._mpv_fakes import FakePlayer
from .conftest import QuietProducer, make_creations

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.player import Player
    from punt_vox.daemon.programs.player_directory import PlayerDirectory
    from punt_vox.daemon.programs.sleeper import Sleeper


@final
class FakeEngine:
    """A healthy engine whose player the test controls."""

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

    # None: this engine never says where it is.
    def position_for(self, part: Part | None) -> None:
        return None

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        return None

    async def run(self) -> None:
        return None

    def begin_stop(self) -> None:
        return None


@final
class QuickSleeper:
    """A Sleeper whose backoff ends at once."""

    __slots__ = ()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(0)


async def settle() -> None:
    """Let the loop and the writer run until each waits again."""
    for _ in range(40):
        await asyncio.sleep(0)


@asynccontextmanager
async def live_service(
    root: Path, sleeper: Sleeper
) -> AsyncGenerator[tuple[ProgramService, FakePlayer]]:
    """Yield a running service over the albums in *root*, and its player."""
    player = FakePlayer()
    service = ProgramService(
        make_creations(QuietProducer()),
        FilesystemProgramStore(root),
        root,
        sleeper,
        FakeEngine(player),
    )
    tasks = [asyncio.create_task(job()) for job in service.lifetime_jobs()]
    try:
        yield service, player
    finally:
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
