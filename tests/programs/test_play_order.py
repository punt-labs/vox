"""The order tracks play in, through the daemon's handlers, writer and loop."""

from __future__ import annotations

from typing import TYPE_CHECKING

from remove_album.daemon import running

from .conftest import QuietProducer, ready_entry, seed_album

if TYPE_CHECKING:
    from pathlib import Path

    from remove_album.daemon import MusicDaemon

_ALBUM = "a3f1c9"
_OTHER = "bbbbbb"


async def _hear(daemon: MusicDaemon, count: int) -> list[str]:
    """Let ``count`` tracks play to their ends; return those tracks and the next."""
    start = len(daemon.player.parts)
    for _ in range(count):
        daemon.player.handles[-1].finish()
        await daemon.player.wait_for(len(daemon.player.parts) + 1)
    return [part.identity for part in daemon.player.parts[start - 1 :]]


async def test_an_album_plays_in_order_and_starts_over(tmp_path: Path) -> None:
    seed_album(tmp_path, *range(1, 7), album_id=_ALBUM)
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.play(_ALBUM)
        heard = await _hear(daemon, 6)
    assert heard == [f"{_ALBUM}/{i:03d}.mp3" for i in (1, 2, 3, 4, 5, 6, 1)]


async def test_several_albums_play_one_after_the_other(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, 2, 3, album_id=_ALBUM)
    seed_album(tmp_path, 1, 2, 3, album_id=_OTHER)
    async with running(tmp_path, QuietProducer()) as daemon:
        order = [album.id.value for album in daemon.service.catalog_albums()]
        await daemon.ask("program_select", style="techno")
        await daemon.player.wait_for(1)
        heard = await _hear(daemon, 6)
    first, second = order
    assert heard == [
        *(f"{first}/{i:03d}.mp3" for i in (1, 2, 3)),
        *(f"{second}/{i:03d}.mp3" for i in (1, 2, 3)),
        f"{first}/001.mp3",
    ]


async def test_a_track_finished_meanwhile_takes_its_place(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, 2, 4, 5, album_id=_ALBUM)
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.play(_ALBUM)
        await _hear(daemon, 1)
        (album,) = daemon.service.catalog_albums()
        store = album.open()
        store.write_target(3).write_bytes(b"audio")
        store.record(ready_entry(3))
        heard = await _hear(daemon, 3)
    assert heard == [f"{_ALBUM}/{i:03d}.mp3" for i in (2, 3, 4, 5)]
