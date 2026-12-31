"""The speed of a program, through a real mpv: the pitch, the clock, how it lasts."""

from __future__ import annotations

import asyncio
import itertools
import os
import signal
import struct
import wave
from typing import TYPE_CHECKING

import pytest
from _playback_rate import Stretch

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


async def _stretch(
    album: SilentAlbum, speed: float, within: float, seconds: float = 2.0
) -> Stretch:
    """Return what mpv plays in *seconds*; fail if *speed* could be 0.5 higher."""
    first = await album.reading()
    await asyncio.sleep(seconds)
    played = Stretch(first, await album.reading(), margin=within * seconds)
    assert played.tells_apart(speed, speed + 0.5), f"too slow to judge: {played}"
    return played


async def _check_moves_at(
    album: SilentAlbum, speed: float, within: float, seconds: float = 2.0
) -> None:
    """Fail unless mpv plays at *speed*, which rules out a speed 0.5 higher."""
    played = await _stretch(album, speed, within, seconds)
    assert played.fits(speed), f"wrong speed, not {speed}: {played}"


async def _check_plays_at(album: SilentAlbum, speed: float, within: float) -> None:
    """Fail unless mpv plays at *speed*; a busy machine may stall it at times."""
    wrong: list[Stretch] = []
    for _ in range(3):
        played = await _stretch(album, speed, within)
        if played.fits(speed):
            return
        wrong.append(played)
    pytest.fail(f"wrong speed, not {speed}, each time: {wrong}")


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
        await _check_plays_at(album, 1.0, within=0.05)
        album.service.set_speed(Format.PLAYLIST, 1.5)
        position = album.service.status().position
        assert position is not None
        assert position.speed == 1.5  # said before mpv has answered
        await _check_plays_at(album, 1.5, within=0.08)
        await album.check_shown(within=0.35)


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
        await _check_moves_at(album, 0.0, within=0.02, seconds=1.0)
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
        await _check_moves_at(album, 1.5, within=0.08)
