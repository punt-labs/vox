"""Ten-second skips and the end of an album, through a real, silent mpv."""

from __future__ import annotations

import asyncio
import math
import time
from typing import TYPE_CHECKING

import pytest

from levels.silent_album import TRACK_S, SilentAlbum, playing

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.levels

_NEAR_S = 0.4
"""How far mpv may play on between a skip and the look at where it is."""


async def _until_at(album: SilentAlbum, seconds: float) -> None:
    """Wait until mpv is at *seconds* in the file, give or take what it plays on."""
    until = time.monotonic() + 5
    while not -0.2 <= (at := await album.position()) - seconds <= _NEAR_S:
        assert time.monotonic() < until, f"mpv is at {at}, not {seconds}"
        await asyncio.sleep(0.01)


def _shown_s(album: SilentAlbum) -> float:
    position = album.service.status().position
    assert position is not None
    return position.at(time.monotonic()) / 1000


def _track(album: SilentAlbum) -> int | None:
    now = album.service.status().now_playing
    return None if now is None else now.index


async def test_a_skip_moves_ten_seconds_each_way(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        before = await album.position()
        assert album.service.skip_forward()
        assert _shown_s(album) == pytest.approx(before + 10, abs=_NEAR_S)
        await _until_at(album, before + 10)
        assert album.service.skip_back()
        await _until_at(album, before)
        await asyncio.sleep(1.5)  # long enough for the reader to ask again
        least, heard, most = _shown_s(album), await album.position(), _shown_s(album)
        assert least - 0.3 <= heard <= most + 0.3
        assert await album.read("pause") is False


async def test_a_skip_back_stops_at_the_start(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        album.service.skip_back()
        await _until_at(album, 0.0)
        assert _track(album) == 1


async def test_a_skip_is_refused_until_a_restarted_mpv_has_the_track_again(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        await album.command("quit")
        async with asyncio.timeout(5):
            while album.service.skip_forward():
                await asyncio.sleep(0.001)
        async with asyncio.timeout(15):
            while not album.service.skip_forward():
                await asyncio.sleep(0.01)
        await _until_at(album, 10.0)
        assert _track(album) == 1


async def test_a_skip_in_the_last_second_lets_the_track_end(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        for _ in range(3):
            album.service.skip_forward()
        await album.play_past(TRACK_S - 0.7)
        before = await album.position()
        for _ in range(10):  # each would take it back to one second before the end
            album.service.skip_forward()
            await asyncio.sleep(0.05)
        after = await album.position()
        assert after >= before or _track(album) == 2
        async with asyncio.timeout(3):
            while _track(album) != 2:
                await asyncio.sleep(0.01)
        await album.play_past(0.5)
        assert await album.read("filename") == "002.mp3"


async def test_a_paused_track_stays_paused_at_its_end(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        album.service.pause()
        for _ in range(5):
            album.service.skip_forward()
        await _until_at(album, TRACK_S - 1.0)
        await asyncio.sleep(1.5)
        assert await album.read("pause") is True
        assert await album.read("filename") == "001.mp3"
        assert _shown_s(album) == pytest.approx(TRACK_S - 1.0, abs=0.3)
        assert _track(album) == 1

        album.service.resume()
        async with asyncio.timeout(5):
            while _track(album) != 2:
                await asyncio.sleep(0.01)
        await album.play_past(0.5)
        assert await album.read("filename") == "002.mp3"


async def test_the_album_stops_after_its_last_track(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        album.service.advance()
        async with asyncio.timeout(5):
            while _track(album) != 2 or album.service.status().position is None:
                await asyncio.sleep(0.01)
        for _ in range(3):
            album.service.skip_forward()
        async with asyncio.timeout(5):
            while not album.service.status().is_idle:
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.5)
        assert await album.position() == math.inf  # mpv holds no file
        assert album.service.status().is_idle
        assert album.service.skip_forward() is False


async def test_a_damaged_last_track_ends_the_album_and_says_so(
    tmp_path: Path,
    socket: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        for track in tmp_path.rglob("002.mp3"):
            track.write_bytes(b"not a recording")
        album.service.advance()
        async with asyncio.timeout(15):
            while not album.service.status().is_idle:
                await asyncio.sleep(0.05)
        assert album.service.status().summary().splitlines()[0] == (
            "Nothing playing. The last track could not be played: "
            "the track's file could not be played"
        )
    assert "mpv could not play the file: unrecognized file format" in caplog.text


async def test_a_skip_on_a_paused_damaged_track_is_refused(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        assert album.service.status().can_skip
        for track in tmp_path.rglob("002.mp3"):
            track.write_bytes(b"not a recording")
        album.service.pause()
        album.service.advance()
        async with asyncio.timeout(15):
            while album.service.status().can_skip:
                await asyncio.sleep(0.05)
        assert "cannot be played" in album.service.status().summary()
        assert not album.service.skip_forward()
        assert not album.service.skip_back()
        assert album.service.prev()
        async with asyncio.timeout(15):
            while not album.service.skip_forward():
                await asyncio.sleep(0.05)
        assert album.service.status().can_skip
