"""What the status line says while playback is held on a track that cannot play.

Each test drives the real service, loop and channel over a fake player, and
reads the line ``vox music status`` prints.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.service import ProgramService

from ._mpv_fakes import FakePlayer
from .conftest import QuietProducer, make_creations, seed_album

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from punt_vox.daemon.programs.player import Player
    from punt_vox.daemon.programs.player_directory import PlayerDirectory

_BAD = "this track cannot be played (no such file)"


@final
class _FakeEngine:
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

    async def run(self) -> None:
        return None

    def begin_stop(self) -> None:
        return None


@final
class _StuckSleeper:
    """A Sleeper whose backoff never ends by itself."""

    __slots__ = ()

    async def sleep(self, seconds: float) -> None:
        await asyncio.Event().wait()


@final
class _QuickSleeper:
    """A Sleeper whose backoff ends at once."""

    __slots__ = ()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(0)


async def _settle() -> None:
    for _ in range(40):
        await asyncio.sleep(0)


def _line(service: ProgramService) -> str:
    """Return the status line without the album's name."""
    return service.status().summary().partition(" — ")[2]


@asynccontextmanager
async def _playing(
    root: Path, *indices: int, sleeper: _StuckSleeper | _QuickSleeper
) -> AsyncGenerator[tuple[ProgramService, FakePlayer]]:
    """Yield a service playing a fresh album of *indices*, and its player."""
    seed_album(root, *indices)
    player = FakePlayer()
    service = ProgramService(
        make_creations(QuietProducer()),
        FilesystemProgramStore(root),
        root,
        sleeper,
        _FakeEngine(player),
    )
    tasks = [asyncio.create_task(job()) for job in service.lifetime_jobs()]
    try:
        service.replay_album(AlbumId("a3f1c9"))
        await player.wait_for(1)
        yield service, player
    finally:
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def _next_onto_a_bad_track(service: ProgramService, player: FakePlayer) -> None:
    player.fail_next_load(ValueError("no such file"))
    service.advance()
    await _settle()


class TestTheFaultBelongsToItsTrack:
    async def test_a_step_away_shows_no_fault_of_the_track_left(
        self, tmp_path: Path
    ) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_StuckSleeper()) as (
            service,
            player,
        ):
            await _next_onto_a_bad_track(service, player)
            service.pause()
            player.become_not_ready()  # the next track cannot load yet
            service.advance()
            await _settle()
            assert _line(service) == "paused 3 of 3"

    async def test_a_step_ends_the_backoff(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_StuckSleeper()) as (
            service,
            player,
        ):
            await _next_onto_a_bad_track(service, player)
            service.advance()
            await _settle()
            assert [part.index for part in player.parts] == [1, 3]

    async def test_a_step_ends_the_backoff_of_a_lost_mpv(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_StuckSleeper()) as (
            service,
            player,
        ):
            player.fail_next_load(ConnectionError("lost"))
            service.advance()
            await _settle()
            service.advance()
            await _settle()
            assert [part.index for part in player.parts] == [1, 3]

    async def test_stop_ends_the_backoff(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, sleeper=_StuckSleeper()) as (
            service,
            player,
        ):
            await _next_onto_a_bad_track(service, player)
            service.stop()
            await _settle()
            # Once for the refused part, once as the loop goes idle.
            assert player.stops == 2


class TestAdviceDuringACall:
    """A call holds the music whatever the listener does, so resume moves nothing."""

    async def test_next_is_the_only_way_offered(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_QuickSleeper()) as (
            service,
            player,
        ):
            with service.hold_music_for_call():
                await _next_onto_a_bad_track(service, player)
                assert _line(service) == f"paused 2 of 3: {_BAD}; next moves on"

    async def test_the_last_track_offers_no_way(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, sleeper=_QuickSleeper()) as (
            service,
            player,
        ):
            with service.hold_music_for_call():
                await _next_onto_a_bad_track(service, player)
                assert _line(service) == f"paused 2 of 2: {_BAD}"


class TestATrackThatLeftTheAlbum:
    """The track is still loaded, so the album is not stopped."""

    @staticmethod
    def _drop_first_track(root: Path) -> None:
        for album in root.iterdir():
            shutil.rmtree(album)
        seed_album(root, 2, 3)

    async def test_paused(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_QuickSleeper()) as (service, _):
            service.pause()
            self._drop_first_track(tmp_path)
            assert _line(service) == "paused on a track no longer in the album"

    async def test_playing(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_QuickSleeper()) as (service, _):
            self._drop_first_track(tmp_path)
            assert _line(service) == "playing a track no longer in the album"

    async def test_paused_on_one_that_cannot_play(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_QuickSleeper()) as (
            service,
            player,
        ):
            service.pause()
            player.fail_next_load(ValueError("no such file"))
            service.prev()  # starts track 1 again, and it is refused
            await _settle()
            self._drop_first_track(tmp_path)
            assert _line(service) == (
                f"paused on a track no longer in the album: {_BAD}"
            )
