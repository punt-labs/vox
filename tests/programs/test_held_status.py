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
from unittest.mock import AsyncMock

import pytest
from starlette.websockets import WebSocket

from punt_vox.core.types.programs.mpv_event import EndFileReason
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.service import ProgramService
from punt_vox.daemon.programs.transport_handler import TransportHandler

from ._mpv_fakes import FakePlayer
from .conftest import QuietProducer, make_creations, seed_album

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable
    from pathlib import Path

    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.part import Part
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
    return service.status().summary().splitlines()[0].partition(" — ")[2]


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

    async def test_a_middle_track_offers_next_and_previous(
        self, tmp_path: Path
    ) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_QuickSleeper()) as (
            service,
            player,
        ):
            with service.hold_music_for_call():
                await _next_onto_a_bad_track(service, player)
                assert _line(service) == (
                    f"paused 2 of 3: {_BAD}; next or previous moves on"
                )

    async def test_previous_leaves_the_last_track_as_offered(
        self, tmp_path: Path
    ) -> None:
        async with _playing(tmp_path, 1, 2, sleeper=_QuickSleeper()) as (
            service,
            player,
        ):
            with service.hold_music_for_call():
                await _next_onto_a_bad_track(service, player)
                assert _line(service) == f"paused 2 of 2: {_BAD}; previous moves on"
                service.prev()
                await _settle()
                assert _line(service) == "paused 1 of 2"
                assert [part.index for part in player.parts] == [1, 1]


class TestATrackThatLeftTheAlbum:
    """The track is still loaded, so the album is not stopped."""

    @staticmethod
    def _drop_first_track(root: Path) -> None:
        for album in root.glob("*-a3f1c9"):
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

    @pytest.mark.parametrize("step", [ProgramService.advance, ProgramService.prev])
    async def test_a_step_while_paused_loads_the_first_track_paused(
        self, tmp_path: Path, step: Callable[[ProgramService], bool]
    ) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_QuickSleeper()) as (
            service,
            player,
        ):
            service.pause()
            self._drop_first_track(tmp_path)
            step(service)
            await _settle()
            assert [part.index for part in player.parts] == [1, 2]
            assert player.paused_flags[-1]
            assert not service.status().unlisted
            assert _line(service) == "paused 1 of 2"

    async def test_resume_plays_the_same_track_on(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_QuickSleeper()) as (
            service,
            player,
        ):
            service.pause()
            self._drop_first_track(tmp_path)
            service.resume()
            await _settle()
            assert ([part.index for part in player.parts], player.resumes) == ([1], 1)
            assert service.status().unlisted
            assert _line(service) == "playing a track no longer in the album"

    async def test_stop_leaves_no_unlisted_track(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_QuickSleeper()) as (service, _):
            self._drop_first_track(tmp_path)
            assert service.status().unlisted
            service.stop()
            await _settle()
            assert service.status() == ProgramStatus.idle()

    async def test_another_album_starts_with_a_place(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, 2, album_id="b7e2d4")
        async with _playing(tmp_path, 1, 2, 3, sleeper=_QuickSleeper()) as (service, _):
            self._drop_first_track(tmp_path)
            assert service.status().unlisted
            service.replay_album(AlbumId("b7e2d4"))
            await _settle()
            assert not service.status().unlisted
            assert _line(service) == "playing 1 of 2"

    async def test_its_end_moves_to_a_track_in_the_album(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_QuickSleeper()) as (
            service,
            player,
        ):
            self._drop_first_track(tmp_path)
            player.handles[0].finish(EndFileReason.EOF)
            await player.wait_for(2)
            assert player.parts[1].index in {2, 3}
            assert not service.status().unlisted

    async def test_its_end_stops_playback_when_no_track_is_left(
        self, tmp_path: Path
    ) -> None:
        async with _playing(tmp_path, 1, sleeper=_QuickSleeper()) as (service, player):
            for album in tmp_path.iterdir():
                shutil.rmtree(album)
            assert service.status().unlisted
            player.handles[0].finish(EndFileReason.EOF)
            await _settle()
            assert (len(player.parts), player.stops) == (1, 1)
            assert not service.status().unlisted
            assert _line(service) == "stopped: no finished tracks are left to play"


class TestSkipsOnATrackThatCannotPlay:
    """There is nothing to move in: the skip is refused, and the status says so."""

    async def test_one_whose_file_is_refused(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_QuickSleeper()) as (
            service,
            player,
        ):
            service.pause()
            await _next_onto_a_bad_track(service, player)
            await self._assert_no_skip(service)

    async def test_one_that_mpv_gave_up_on(self, tmp_path: Path) -> None:
        async with _playing(tmp_path, 1, 2, 3, sleeper=_QuickSleeper()) as (
            service,
            player,
        ):
            service.pause()
            player.handles[0].finish(EndFileReason.ERROR)
            await _settle()
            await self._assert_no_skip(service)

    @staticmethod
    async def _assert_no_skip(service: ProgramService) -> None:
        assert not service.status().can_skip
        for wire_type in ("program_skip_back", "program_skip_forward"):
            websocket = AsyncMock(spec=WebSocket)
            await TransportHandler.handlers(service)[wire_type]({"id": "1"}, websocket)
            reply = websocket.send_json.await_args
            assert reply is not None
            assert reply.args[0]["message"] == (
                "This track cannot be played; nothing moved."
            )
