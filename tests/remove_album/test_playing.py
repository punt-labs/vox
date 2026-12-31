"""Removing an album that plays, is paused, or is about to play."""

from __future__ import annotations

import asyncio
import shutil
from typing import TYPE_CHECKING, Self, final

import pytest
from _waiting import until
from programs.conftest import QuietProducer, seed_album

from punt_vox.daemon.programs.selection import SelectedPart

from .daemon import running

if TYPE_CHECKING:
    from pathlib import Path

    from .daemon import MusicDaemon

_LIVE = "a3f1c9"
_OTHER = "bbbbbb"


@final
class _Window:
    """An open window: what the daemon has each time it says something changed."""

    __slots__ = ("_daemon", "albums", "idle")
    _daemon: MusicDaemon
    albums: list[str]
    idle: bool

    def __new__(cls, daemon: MusicDaemon) -> Self:
        self = super().__new__(cls)
        self._daemon = daemon
        self.albums = []
        self.idle = True
        return self

    def notify_changed(self) -> None:
        self.albums = [a.id.value for a in self._daemon.service.catalog_albums()]
        self.idle = self._daemon.service.status().is_idle


@pytest.mark.parametrize("paused", [False, True])
async def test_removing_the_playing_album_stops_it_and_deletes_it(
    tmp_path: Path, *, paused: bool
) -> None:
    seed_album(tmp_path, 1, 2, album_id=_LIVE)
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.play(_LIVE)
        if paused:
            await daemon.ask("program_pause")
        stops = daemon.player.stops

        reply = await daemon.remove(_LIVE)

        await until(lambda: daemon.player.stops > stops)
        status = daemon.service.status()
        assert (reply, daemon.folders(), await daemon.listed()) == ("removed", [], {})
        assert (status.is_idle, status.paused) == (True, False)


async def test_a_bare_play_does_not_ask_for_the_removed_album(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, album_id=_LIVE)
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.play(_LIVE)
        await daemon.remove(_LIVE)
        reply = await daemon.ask("program_select")
    assert "no album played yet" in str(reply["message"])


async def test_an_album_about_to_play_never_plays(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, album_id=_LIVE)
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.ask("program_select", album_id=_LIVE)  # posted, not applied yet
        reply = await daemon.remove(_LIVE)
        await daemon.service._channel.join()
        assert (reply, daemon.folders()) == ("removed", [])
        assert daemon.service.status().is_idle


async def test_an_open_window_is_told(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, album_id=_LIVE)
    seed_album(tmp_path, 1, album_id=_OTHER)
    async with running(tmp_path, QuietProducer()) as daemon:
        window = _Window(daemon)
        daemon.service.changes.subscribe(window)
        await daemon.play(_LIVE)
        await daemon.remove(_LIVE)
        assert window.albums == [_OTHER]


async def test_playback_has_stopped_before_the_album_is_deleted(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A window reading the player as the album goes finds it already idle."""
    seed_album(tmp_path, 1, album_id=_LIVE)
    async with running(tmp_path, QuietProducer()) as daemon:
        window = _Window(daemon)
        daemon.service.changes.subscribe(window)
        await daemon.play(_LIVE)
        await daemon.remove(_LIVE)
        assert (window.albums, window.idle) == ([], True)
    assert not [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]


async def test_an_album_a_sync_renamed_while_it_played_is_removed(
    tmp_path: Path,
) -> None:
    folder = seed_album(tmp_path, 1, 2, album_id=_LIVE)
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.play(_LIVE)
        (tmp_path / folder).rename(tmp_path / f"night-drive-{_LIVE}")
        reply = await daemon.remove(_LIVE)
        await until(lambda: daemon.service.status().is_idle)
        assert (reply, daemon.folders()) == ("removed", [])


class TestAnotherAlbumPlays:
    async def test_it_plays_on(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, album_id=_LIVE)
        seed_album(tmp_path, 1, album_id=_OTHER)
        async with running(tmp_path, QuietProducer()) as daemon:
            await daemon.play(_OTHER)
            before = (daemon.service.status(), daemon.player.stops)
            await daemon.remove(_LIVE)
            await asyncio.sleep(0)
            assert (daemon.service.status(), daemon.player.stops) == before
            assert daemon.folders() == [_OTHER]

    async def test_one_just_asked_for_still_starts(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The removed album still plays when the other's ``play`` is waiting."""
        seed_album(tmp_path, 1, album_id=_LIVE)
        seed_album(tmp_path, 1, album_id=_OTHER)
        async with running(tmp_path, QuietProducer()) as daemon:
            daemon.service.changes.subscribe(_Window(daemon))
            await daemon.play(_LIVE)
            await daemon.ask("program_select", album_id=_OTHER)
            await daemon.remove(_LIVE)
            await until(lambda: len(daemon.player.parts) == 2)
            assert _OTHER in daemon.player.parts[-1].identity
        assert not [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]

    async def test_a_mix_plays_on_without_the_removed_album(
        self, tmp_path: Path
    ) -> None:
        for album_id in (_LIVE, _OTHER):
            seed_album(tmp_path, 1, style="dub", album_id=album_id)
        async with running(tmp_path, QuietProducer()) as daemon:
            await daemon.ask("program_select", album_id="dub")
            await daemon.player.wait_for(1)
            silent = {_LIVE, _OTHER} - {SelectedPart.album_of(daemon.player.parts[0])}
            await daemon.remove(silent.pop())
            now = daemon.service.status().now_playing
            assert now is not None
            assert (now.index, now.of) == (1, 1)

    @pytest.mark.parametrize("asked", [True, False])
    async def test_only_an_album_that_vanished_by_itself_is_an_error(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, *, asked: bool
    ) -> None:
        folders = {
            album_id: tmp_path / seed_album(tmp_path, 1, style="dub", album_id=album_id)
            for album_id in (_LIVE, _OTHER)
        }
        async with running(tmp_path, QuietProducer()) as daemon:
            await daemon.ask("program_select", album_id="dub")
            await daemon.player.wait_for(1)
            playing = SelectedPart.album_of(daemon.player.parts[0])
            (silent,) = folders.keys() - {playing}
            if asked:
                await daemon.remove(silent)
            else:
                shutil.rmtree(folders[silent])
            fault = daemon.service.status().playback_error
        errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
        gone = [m for m in errors if m.startswith(f"album {silent} is gone")]
        assert (len(gone), len(errors)) == ((0, 0) if asked else (1, 1))
        assert (fault is None) is asked


async def test_an_unknown_id_is_an_error(tmp_path: Path) -> None:
    async with running(tmp_path, QuietProducer()) as daemon:
        reply = await daemon.ask("music_remove", album="abcdef")
    assert (reply["type"], reply["message"]) == ("error", "no album named 'abcdef'")
