"""Playing a chosen track, through the daemon's handlers, writer and loop."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from remove_album.daemon import running

from .conftest import QuietProducer, seed_album

if TYPE_CHECKING:
    from pathlib import Path

    from remove_album.daemon import MusicDaemon

_ALBUM = "a3f1c9"
_OTHER = "bbbbbb"


async def _play_part(daemon: MusicDaemon, **request: object) -> str:
    """Send the play, wait for its load, and return the track that was loaded."""
    loads = len(daemon.player.parts)
    reply = await daemon.ask("program_select", **request)
    assert reply["type"] == "program_select", reply
    await daemon.player.wait_for(loads + 1)
    return daemon.player.parts[-1].identity


async def test_it_starts_there_and_goes_on_in_order(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, 2, 3, album_id=_ALBUM)
    async with running(tmp_path, QuietProducer()) as daemon:
        chosen = await _play_part(daemon, album_id=_ALBUM, part=2)
        daemon.player.handles[-1].finish()
        await daemon.player.wait_for(2)
        after = daemon.player.parts[-1].identity
    assert (chosen, after) == (f"{_ALBUM}/002.mp3", f"{_ALBUM}/003.mp3")


async def test_the_number_is_the_place_among_the_finished_tracks(
    tmp_path: Path,
) -> None:
    seed_album(tmp_path, 1, 3, 4, album_id=_ALBUM)
    async with running(tmp_path, QuietProducer()) as daemon:
        assert await _play_part(daemon, album_id=_ALBUM, part=2) == f"{_ALBUM}/003.mp3"
        place = daemon.service.status().now_playing
    assert place is not None
    assert place.index == 2


async def test_the_track_that_plays_starts_again(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, 2, album_id=_ALBUM)
    async with running(tmp_path, QuietProducer()) as daemon:
        first = await _play_part(daemon, album_id=_ALBUM, part=2)
        again = await _play_part(daemon, album_id=_ALBUM, part=2)
    assert first == again == f"{_ALBUM}/002.mp3"


async def test_it_sounds_though_the_music_was_paused(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, 2, album_id=_ALBUM)
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.play(_ALBUM)
        daemon.service.pause()
        await _play_part(daemon, album_id=_ALBUM, part=2)
        assert daemon.player.paused_flags[-1] is False
        assert not daemon.service.status().paused


async def test_without_an_album_it_is_a_track_of_the_last_one(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, 2, album_id=_ALBUM)
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.play(_ALBUM)
        assert await _play_part(daemon, part=2) == f"{_ALBUM}/002.mp3"


async def test_with_several_albums_it_counts_through_them(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, 2, album_id=_ALBUM)
    seed_album(tmp_path, 1, 2, album_id=_OTHER)
    async with running(tmp_path, QuietProducer()) as daemon:
        second = daemon.service.catalog_albums()[1].id.value
        heard = await _play_part(daemon, album_id="techno", part=3)
    assert heard == f"{second}/001.mp3"


def _delete_second(root: Path) -> None:
    (track,) = root.glob(f"*-{_OTHER}/002.mp3")
    track.unlink()


@pytest.mark.parametrize(
    ("part", "said"),
    [
        (3, "cannot play track 3: there are 2 finished tracks"),
        (0, "cannot play track 0: there are 2 finished tracks"),
        (-1, "cannot play track -1: there are 2 finished tracks"),
        (2, "cannot play track 2: its audio file is missing"),
        ("2", "field 'part' must be a whole number, got str"),
        (True, "field 'part' must be a whole number, got bool"),
    ],
)
async def test_a_track_that_cannot_play_leaves_the_music_alone(
    tmp_path: Path, part: object, said: str
) -> None:
    seed_album(tmp_path, 1, 2, album_id=_ALBUM)
    seed_album(tmp_path, 1, 2, album_id=_OTHER)
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.play(_ALBUM)
        daemon.service.pause()
        _delete_second(tmp_path)

        reply = await daemon.ask("program_select", album_id=_OTHER, part=part)

        assert reply["type"] == "error"
        assert reply["message"] == said
        assert daemon.service.status().paused
        assert len(daemon.player.parts) == 1
        # A bare play still means the album that plays.
        assert await _play_part(daemon) == f"{_ALBUM}/001.mp3"
