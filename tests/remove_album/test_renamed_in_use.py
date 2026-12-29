"""Removing an album whose folder was renamed while it was playing or being made."""

from __future__ import annotations

from typing import TYPE_CHECKING

from _waiting import until
from programs.conftest import QuietProducer, seed_album
from programs.creation_fakes import GatedProducer

from .daemon import running

if TYPE_CHECKING:
    from pathlib import Path

_ID = "a3f1c9"


def _plain(root: Path, name: str) -> Path:
    """Put the album in a folder whose name says nothing of its id."""
    return (root / seed_album(root, 1, 2, album_id=_ID)).rename(root / name)


def _names(root: Path) -> list[str]:
    return sorted(path.name for path in root.iterdir())


async def test_one_renamed_while_it_plays_is_stopped(tmp_path: Path) -> None:
    mix = _plain(tmp_path, "Mix")
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.play(_ID)
        mix.rename(tmp_path / "Renamed")
        await daemon.listed()
        stops = daemon.player.stops
        reply = await daemon.remove(_ID)
        await until(lambda: daemon.player.stops > stops)
        assert (reply, _names(tmp_path)) == ("removed", [])
        assert daemon.service.status().is_idle


async def test_one_renamed_while_it_plays_still_shows_its_track(tmp_path: Path) -> None:
    mix = _plain(tmp_path, "Mix")
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.play(_ID)
        mix.rename(tmp_path / "Renamed")
        await daemon.listed()
        now = daemon.service.status().now_playing
        assert now is not None
        assert (now.index, now.of) == (1, 2)


async def test_an_album_in_the_old_folder_name_plays_on(tmp_path: Path) -> None:
    """Another album may take the name; removing the renamed one leaves it be."""
    mix = _plain(tmp_path, "Mix")
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.listed()
        mix.rename(tmp_path / "Renamed")
        (tmp_path / seed_album(tmp_path, 1, album_id="bbbbbb")).rename(mix)
        await daemon.play("bbbbbb")
        stops = daemon.player.stops
        await daemon.remove(_ID)
        assert (daemon.service.status().is_playing, daemon.player.stops) == (
            True,
            stops,
        )
        assert _names(tmp_path) == ["Mix"]


async def test_one_renamed_while_it_is_made_is_cancelled(tmp_path: Path) -> None:
    producer = GatedProducer()
    async with running(tmp_path, producer) as daemon:
        album_id = await daemon.create("techno")
        await until(lambda: producer.in_flight == 3)
        (folder,) = tmp_path.iterdir()
        folder.rename(tmp_path / "Renamed")
        reply = await daemon.remove(album_id)
        assert (reply, _names(tmp_path), producer.in_flight) == ("removed", [], 0)
