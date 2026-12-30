"""The speed of a program, through a real mpv: the pitch, the clock, how it lasts."""

from __future__ import annotations

import asyncio
import itertools
import os
import signal
import struct
import time
import wave
from typing import TYPE_CHECKING

import pytest

from levels.silent_album import ALBUM, TRACK_S, SilentAlbum, playing, serving
from punt_vox.core.types.programs import Format

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.levels

_TONE_HZ = 440


def _hertz(sound: Path) -> float:
    """Return the pitch of a steady tone, from how often it crosses zero."""
    with wave.open(str(sound), "rb") as file:
        channels, rate, frames = file.getnchannels(), file.getframerate(), 5
        file.setpos(10 * rate)  # well inside the track
        raw = file.readframes(frames * rate)
        assert file.getsampwidth() == 2
    samples = struct.unpack(f"<{len(raw) // 2}h", raw)[::channels]
    pairs = itertools.pairwise(samples)
    return sum(one < 0 <= two for one, two in pairs) / frames


def _seconds(sound: Path) -> float:
    with wave.open(str(sound), "rb") as file:
        frames, rate = file.getnframes(), file.getframerate()
    return frames / rate


async def _rate(album: SilentAlbum, seconds: float = 2.0) -> float:
    """Return how many seconds of the file mpv plays in one second."""
    began, since = await album.position(), time.monotonic()
    await asyncio.sleep(seconds)
    return (await album.position() - began) / (time.monotonic() - since)


async def _plays_at(album: SilentAlbum, speed: float, within: float) -> bool:
    """Return whether mpv plays at *speed*; a busy machine may stall it at times."""
    for _ in range(3):
        if await _rate(album) == pytest.approx(speed, abs=within):
            return True
    return False


@pytest.mark.parametrize("speed", [1.0, 1.5])
async def test_a_faster_program_is_shorter_and_keeps_its_pitch(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch, speed: float
) -> None:
    """mpv writes what it would play to a file, which ends up holding the last track."""
    sound = tmp_path / "heard.wav"
    flags = ("--ao=pcm", f"--ao-pcm-file={sound}", "--audio-format=s16")
    async with serving(tmp_path / "music", socket, monkeypatch, *flags) as service:
        service.set_speed(Format.PLAYLIST, speed)
        service.replay_album(ALBUM)
        async with asyncio.timeout(30):
            while service.status().is_idle:
                await asyncio.sleep(0.01)
            while not service.status().is_idle:
                await asyncio.sleep(0.01)
    assert _seconds(sound) == pytest.approx(TRACK_S / speed, abs=0.5)
    assert _hertz(sound) == pytest.approx(_TONE_HZ, abs=5)


async def test_a_change_is_heard_at_once_and_the_clock_follows(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        assert await _plays_at(album, 1.0, within=0.05)
        album.service.set_speed(Format.PLAYLIST, 1.5)
        position = album.service.status().position
        assert position is not None
        assert position.speed == 1.5  # said before mpv has answered
        assert await _plays_at(album, 1.5, within=0.08)
        position = album.service.status().position
        assert position is not None
        shown = position.at(time.monotonic()) / 1000
        assert shown == pytest.approx(await album.position(), abs=0.35)


async def test_the_speed_lasts_across_tracks_and_a_restart_of_mpv(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        album.service.set_speed(Format.PLAYLIST, 1.25)
        album.service.advance()
        async with asyncio.timeout(10):
            while await album.read("filename") != "002.mp3":
                await asyncio.sleep(0.01)
        assert await album.read("speed") == 1.25

        pid = await album.read("pid")
        assert isinstance(pid, int)
        os.kill(pid, signal.SIGKILL)
        album.service.skip_forward()  # dropped: there is no mpv to take it
        album.service.set_speed(Format.PLAYLIST, 1.4)
        async with asyncio.timeout(10):
            while album.service.status().position is not None:
                await asyncio.sleep(0.001)
            while album.service.status().position is None:
                await asyncio.sleep(0.01)
        assert await album.read("speed") == 1.4
        assert await album.read("filename") == "002.mp3"
        assert await album.position() < 3.0  # from the start of the track


async def test_a_paused_track_stays_paused_through_a_change(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        album.service.pause()
        album.service.set_speed(Format.PLAYLIST, 1.3)
        await asyncio.sleep(1.5)
        assert await album.read("pause") is True
        assert await _rate(album, 1.0) == pytest.approx(0.0, abs=0.02)
        assert await album.read("speed") == 1.3


async def test_a_call_holds_the_music_through_a_skip_and_a_change(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        with album.service.hold_music_for_call():
            await asyncio.sleep(0.3)
            held = await album.position()
            assert album.service.skip_forward()
            album.service.set_speed(Format.PLAYLIST, 1.5)
            await asyncio.sleep(1.0)
            assert await album.read("pause") is True
            # A paused mpv reports up to 0.3 s less than the place it was sent to.
            assert await album.position() == pytest.approx(held + 10, abs=0.4)
        # The first moves after a hold make up for that, and are not its speed.
        await album.play_past(held + 10.5)
        assert await _rate(album) == pytest.approx(1.5, abs=0.08)
