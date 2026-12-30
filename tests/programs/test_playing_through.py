"""How a program is played through: its order, its end, shuffle, repeat and next.

Each test drives the real service, loop and channel over a fake player, ends the
parts by hand, and reads which parts were loaded and what the status says.
"""

from __future__ import annotations

import shutil
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Self, final

import pytest

from punt_vox.core.types.programs import Format
from punt_vox.core.types.programs.playback_fault import PlaybackFaultKind
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_tags import TagQuery
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore

from ._live_service import QuickSleeper, live_service, settle
from .conftest import ready_entry, seed_album

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from punt_vox.daemon.programs.service import ProgramService

    from ._mpv_fakes import FakePlayer

_ALBUM = AlbumId("a3f1c9")
_BOOK = AlbumId("b00c01")


@final
class _Listener:
    """Someone who plays a program and lets its parts end."""

    __slots__ = ("_player", "service")
    _player: FakePlayer
    service: ProgramService

    def __new__(cls, service: ProgramService, player: FakePlayer) -> Self:
        self = super().__new__(cls)
        self.service = service
        self._player = player
        return self

    @property
    def heard(self) -> list[int]:
        """Return the numbers of the parts loaded, in order."""
        return [part.index for part in self._player.parts]

    @property
    def headline(self) -> str:
        return self.service.status().summary().splitlines()[0]

    async def play(self, album: AlbumId | None = _ALBUM) -> None:
        self.service.replay_album(album)
        await settle()

    async def part_ends(self, times: int = 1) -> None:
        for _ in range(times):
            self._player.handles[-1].finish()
            await settle()

    async def next(self) -> bool:
        accepted = self.service.advance()
        await settle()
        return accepted

    async def previous(self) -> bool:
        accepted = self.service.prev()
        await settle()
        return accepted


@asynccontextmanager
async def _listening(root: Path) -> AsyncGenerator[_Listener]:
    async with live_service(root, QuickSleeper()) as (service, player):
        yield _Listener(service, player)


def _finish_part(root: Path, locator: str, index: int) -> None:
    """Add a finished part to the album, as a creation does."""
    store = FilesystemProgramStore(root).open(locator)
    store.write_target(index).write_bytes(b"audio")
    store.record(ready_entry(index))


class TestTheEnd:
    async def test_the_album_plays_in_order_and_stops(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, 2, 3)
        async with _listening(tmp_path) as listener:
            await listener.play()
            await listener.part_ends(3)
            assert listener.heard == [1, 2, 3]
            assert listener.headline == "Nothing playing."
            assert listener.service.status().is_idle

    async def test_a_bare_play_then_starts_the_album_again(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path, 1, 2)
        async with _listening(tmp_path) as listener:
            await listener.play()
            await listener.part_ends(2)
            await listener.play(None)
            assert listener.heard == [1, 2, 1]

    async def test_several_albums_play_one_after_the_other(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path, 1, 2)
        seed_album(tmp_path, 1, album_id="ffff01")
        async with _listening(tmp_path) as listener:
            listener.service.replay(TagQuery(style="techno"))
            await settle()
            await listener.part_ends(3)
            assert len(listener.heard) == 3
            assert listener.service.status().is_idle

    async def test_a_part_finished_during_the_last_one_is_played(
        self, tmp_path: Path
    ) -> None:
        locator = seed_album(tmp_path, 1)
        async with _listening(tmp_path) as listener:
            await listener.play()
            _finish_part(tmp_path, locator, 2)
            await listener.part_ends()
            assert listener.heard == [1, 2]

    async def test_one_finished_after_the_end_does_not_start_by_itself(
        self, tmp_path: Path
    ) -> None:
        locator = seed_album(tmp_path, 1)
        async with _listening(tmp_path) as listener:
            await listener.play()
            await listener.part_ends()
            _finish_part(tmp_path, locator, 2)
            await settle()
            assert listener.service.status().is_idle
            assert listener.heard == [1]

    async def test_a_last_part_that_cannot_play_ends_the_album(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path, 1, 2)
        async with live_service(tmp_path, QuickSleeper()) as (service, player):
            listener = _Listener(service, player)
            await listener.play()
            player.fail_next_load(ValueError("no such file"))
            await listener.part_ends()
            assert service.status().is_idle


class TestAnEndThatCouldNotPlay:
    """The idle status says why, until the next play or stop."""

    _WORDS = "Nothing playing. The last track could not be played: no such file"

    @staticmethod
    async def _ended(service: ProgramService, player: FakePlayer) -> _Listener:
        """Play an album whose first part cannot play, to its end."""
        listener = _Listener(service, player)
        player.fail_next_load(ValueError("no such file"))
        await listener.play()
        return listener

    async def test_the_status_says_what_went_wrong(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1)
        async with live_service(tmp_path, QuickSleeper()) as (service, player):
            listener = await self._ended(service, player)
            status = service.status()
            assert status.is_idle
            fault = status.playback_error
            assert fault is not None
            assert (fault.kind, fault.reason) == (
                PlaybackFaultKind.TRACK_ERROR,
                "no such file",
            )
            assert listener.headline == self._WORDS

    async def test_a_last_part_alone_is_enough(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, 2)
        async with live_service(tmp_path, QuickSleeper()) as (service, player):
            listener = _Listener(service, player)
            await listener.play()
            player.fail_next_load(ValueError("no such file"))
            await listener.part_ends()
            assert listener.headline == self._WORDS

    async def test_an_earlier_part_is_not_the_end(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, 2)
        async with live_service(tmp_path, QuickSleeper()) as (service, player):
            listener = await self._ended(service, player)
            await listener.part_ends()
            assert service.status().is_idle
            assert service.status().playback_error is None

    async def test_a_stop_ends_the_words(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1)
        async with live_service(tmp_path, QuickSleeper()) as (service, player):
            listener = await self._ended(service, player)
            service.stop()
            await settle()
            assert service.status().playback_error is None
            assert listener.headline == "Nothing playing."

    async def test_a_play_ends_them_before_mpv_takes_the_part(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path, 1)
        async with live_service(tmp_path, QuickSleeper()) as (service, player):
            listener = await self._ended(service, player)
            player.become_not_ready()
            await listener.play()
            assert service.status().is_playing
            assert service.status().playback_error is None


class TestRepeat:
    async def test_the_first_part_follows_the_last(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, 2)
        async with _listening(tmp_path) as listener:
            listener.service.set_repeat(Format.PLAYLIST, on=True)
            await listener.play()
            await listener.part_ends(4)
            assert listener.heard == [1, 2, 1, 2, 1]

    async def test_turned_off_the_album_ends_with_its_last_part(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path, 1, 2)
        async with _listening(tmp_path) as listener:
            listener.service.set_repeat(Format.PLAYLIST, on=True)
            await listener.play()
            await listener.part_ends(2)
            listener.service.set_repeat(Format.PLAYLIST, on=False)
            await listener.part_ends(2)
            assert listener.heard == [1, 2, 1, 2]
            assert listener.service.status().is_idle


class TestShuffle:
    async def test_every_part_plays_once_and_playback_stops(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path, 1, 2, 3, 4, 5)
        async with _listening(tmp_path) as listener:
            listener.service.set_shuffle(Format.PLAYLIST, on=True)
            await listener.play()
            await listener.part_ends(5)
            assert sorted(listener.heard) == [1, 2, 3, 4, 5]
            assert listener.service.status().is_idle

    async def test_turning_it_on_or_off_interrupts_nothing(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path, 1, 2)
        async with _listening(tmp_path) as listener:
            await listener.play()
            for on in (True, False):
                listener.service.set_shuffle(Format.PLAYLIST, on=on)
                listener.service.set_repeat(Format.PLAYLIST, on=on)
                await settle()
            assert listener.heard == [1]

    async def test_previous_returns_to_the_part_heard_before(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path, 1, 2, 3, 4, 5)
        async with _listening(tmp_path) as listener:
            listener.service.set_shuffle(Format.PLAYLIST, on=True)
            await listener.play()
            await listener.next()
            await listener.next()
            await listener.previous()
            assert listener.heard[3] == listener.heard[1]

    async def test_a_deleted_album_is_not_returned_to(self, tmp_path: Path) -> None:
        gone = seed_album(tmp_path, 7, album_id="ffff01")
        seed_album(tmp_path, 1, 2)
        async with _listening(tmp_path) as listener:
            listener.service.set_shuffle(Format.PLAYLIST, on=True)
            listener.service.replay(TagQuery(style="techno"))
            await settle()
            await listener.next()
            await listener.next()
            shutil.rmtree(tmp_path / gone)
            heard = len(listener.heard)
            for _ in range(3):
                await listener.previous()
            assert 7 not in listener.heard[heard:]
            assert listener.service.status().now_playing is not None


class TestABook:
    """The player knows a book by its format alone: nothing in it is for music."""

    @staticmethod
    def _seed(root: Path) -> None:
        seed_album(root, 1, 2, 3, album_id=_BOOK.value, fmt=Format.AUDIOBOOK)

    async def test_it_plays_in_order_while_music_is_on_shuffle(
        self, tmp_path: Path
    ) -> None:
        self._seed(tmp_path)
        async with _listening(tmp_path) as listener:
            listener.service.set_shuffle(Format.PLAYLIST, on=True)
            listener.service.set_repeat(Format.PLAYLIST, on=True)
            await listener.play(_BOOK)
            await listener.part_ends(3)
            assert listener.heard == [1, 2, 3]
            assert listener.service.status().is_idle

    async def test_the_status_shows_its_kind_and_its_own_settings(
        self, tmp_path: Path
    ) -> None:
        self._seed(tmp_path)
        async with _listening(tmp_path) as listener:
            listener.service.set_shuffle(Format.PLAYLIST, on=True)
            listener.service.set_repeat(Format.AUDIOBOOK, on=True)
            await listener.play(_BOOK)
            status = listener.service.status()
            assert status.format is Format.AUDIOBOOK
            assert (status.settings.shuffle, status.settings.repeat) == (False, True)


class TestNext:
    async def test_it_is_refused_on_the_last_part(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, 2)
        async with _listening(tmp_path) as listener:
            await listener.play()
            assert await listener.next()
            assert not listener.service.status().has_next
            assert not await listener.next()
            assert listener.heard == [1, 2]

    async def test_repeat_lets_it_go_on_to_the_first(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, 2)
        async with _listening(tmp_path) as listener:
            await listener.play()
            await listener.next()
            listener.service.set_repeat(Format.PLAYLIST, on=True)
            assert listener.service.status().has_next
            assert await listener.next()
            assert listener.heard == [1, 2, 1]

    @pytest.mark.parametrize(
        ("left", "repeat", "follows"),
        [
            ((1, 3, 4), False, [3]),
            ((1,), False, []),
            ((1,), True, [1]),
            ((), True, []),
        ],
    )
    async def test_a_part_that_left_its_album_is_followed_by_the_next_higher(
        self, tmp_path: Path, left: tuple[int, ...], *, repeat: bool, follows: list[int]
    ) -> None:
        locator = seed_album(tmp_path, 1, 2)
        async with _listening(tmp_path) as listener:
            listener.service.set_repeat(Format.PLAYLIST, on=repeat)
            await listener.play()
            await listener.next()
            shutil.rmtree(tmp_path / locator)
            if left:
                seed_album(tmp_path, *left)
            assert listener.service.status().has_next is bool(follows)
            assert await listener.next() is bool(follows)
            assert listener.heard == [1, 2, *follows]

    async def test_before_a_part_that_left_its_album_is_the_next_lower(
        self, tmp_path: Path
    ) -> None:
        locator = seed_album(tmp_path, 1, 2, 3)
        async with _listening(tmp_path) as listener:
            await listener.play()
            await listener.next()
            await listener.next()
            shutil.rmtree(tmp_path / locator)
            seed_album(tmp_path, 1, 2)
            assert await listener.previous()
            assert listener.heard == [1, 2, 3, 2]

    async def test_a_part_ending_at_the_same_moment_does_not_end_the_album(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path, 1, 2)
        async with live_service(tmp_path, QuickSleeper()) as (service, player):
            listener = _Listener(service, player)
            await listener.play()
            player.handles[-1].finish()
            assert await listener.next()
            assert listener.heard == [1, 2]
            assert service.status().is_playing

    async def test_after_the_last_part_ended_nothing_plays(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path, 1)
        async with _listening(tmp_path) as listener:
            await listener.play()
            await listener.part_ends()
            assert not await listener.next()
            assert not await listener.previous()


class TestAHold:
    async def test_a_call_during_the_last_part_keeps_the_album(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path, 1)
        async with _listening(tmp_path) as listener:
            await listener.play()
            with listener.service.hold_music_for_call():
                await listener.part_ends()
                assert listener.service.status().is_playing
            await listener.part_ends()
            assert listener.service.status().is_idle


@pytest.mark.parametrize("order", ["shuffle", "repeat"])
async def test_next_on_the_only_part(tmp_path: Path, order: str) -> None:
    seed_album(tmp_path, 1)
    async with _listening(tmp_path) as listener:
        listener.service.set_shuffle(Format.PLAYLIST, on=order == "shuffle")
        listener.service.set_repeat(Format.PLAYLIST, on=order == "repeat")
        await listener.play()
        assert await listener.next() is (order == "repeat")
