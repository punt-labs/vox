"""Previous on the first track, through the real player and a real, silent mpv."""

from __future__ import annotations

import asyncio
import math
from typing import TYPE_CHECKING

import pytest

from levels.silent_album import PLAYED_S, SilentAlbum, playing

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.levels


async def _restart(album: SilentAlbum) -> float:
    """Press Previous; return the first position mpv reports from the reload."""
    before = await album.position()
    assert PLAYED_S <= before < math.inf
    assert album.service.prev() is True
    async with asyncio.timeout(10):
        while (at := await album.position()) >= before:
            await asyncio.sleep(0.02)
    return at


async def test_previous_on_the_first_track_plays_it_from_the_start(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        assert await album.read("current-ao") == "null"  # nothing sounds
        assert await _restart(album) < 1.0
        assert await album.read("filename") == "001.mp3"
        await album.play_past(0.5)  # and it plays on


async def test_a_paused_album_stays_paused_at_the_start(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        assert album.service.pause() is True
        assert await _restart(album) < 0.2
        await asyncio.sleep(0.5)
        assert await album.position() < 0.2  # not playing on
        assert await album.read("pause") is True
        assert await album.read("filename") == "001.mp3"
