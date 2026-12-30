"""Where the status says playback is, against where a real, silent mpv says it is.

mpv's own ``audio-pts``, read over a second connection, is the measure: it counts
what has reached the audio device. The daemon reads ``time-pos`` only now and then
and works out the time in between, and that is what these tests judge.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import signal
import time
from typing import TYPE_CHECKING

import pytest

from levels.silent_album import TRACK_S, SilentAlbum, playing
from punt_vox.daemon.programs.mpv import position_reader

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.types.programs.playback_position import PlaybackPosition

pytestmark = pytest.mark.levels

logger = logging.getLogger(__name__)

_MAX_ERROR_MS = 250
"""The largest error of a shown position; the display counts whole seconds."""

_MAX_WAIT_S = 0.03
"""The longest wait for mpv's answer that still tells when it was measured."""


async def _shown(album: SilentAlbum) -> PlaybackPosition:
    """Return the position the status shows, once there is one."""
    async with asyncio.timeout(20):
        while (position := album.service.status().position) is None:
            await asyncio.sleep(0.005)
    return position


# None: this sample cannot be judged, as nobody knows when mpv measured it.
async def _error_ms(album: SilentAlbum) -> float | None:
    """Return how far the shown position is ahead of what mpv has sounded.

    On a busy host an answer can take longer than the error it is to measure.
    """
    asked = time.monotonic()
    heard = await album.read("audio-pts")
    waited = time.monotonic() - asked
    if waited > _MAX_WAIT_S:
        return None
    assert isinstance(heard, float)
    position = album.service.status().position
    assert position is not None
    return position.at(asked + waited / 2) - max(0.0, heard) * 1000


async def _worst_error_ms(album: SilentAlbum, seconds: float, what: str) -> float:
    """Return the largest error over *seconds*, and log it."""
    until = time.monotonic() + seconds
    errors: list[float] = []
    while time.monotonic() < until or len(errors) < 10:
        if (error := await _error_ms(album)) is not None:
            errors.append(error)
        await asyncio.sleep(0.05)
    worst = max(errors, key=abs)
    mean = sum(errors) / len(errors)
    logger.info(
        "%s: worst %+.0f ms, mean %+.0f ms, %d samples", what, worst, mean, len(errors)
    )
    return worst


async def _pause_mpv_itself(album: SilentAlbum) -> None:
    """Pause and resume mpv behind voxd's back: only an event can tell of it."""
    for paused in (True, False):
        await album.command("set_property", "pause", paused)
        async with asyncio.timeout(0.8):
            while (await _shown(album)).advancing is paused:
                await asyncio.sleep(0.005)


async def test_the_position_keeps_up_between_two_readings(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Twelve seconds hold one reading carried ten seconds forward, and the next."""
    assert position_reader._INTERVAL_SECONDS == 10.0
    async with playing(tmp_path, socket, monkeypatch) as album:
        position = await _shown(album)
        assert position.duration_ms is not None
        assert abs(position.duration_ms - TRACK_S * 1000) < 100
        assert abs(await _worst_error_ms(album, 12.0, "playing")) < _MAX_ERROR_MS
        line = album.service.status().summary().splitlines()[0].partition(" — ")[2]
        assert re.fullmatch(r"playing 1 of 2, 0:1\d of 0:30", line)


async def test_a_pause_and_a_resume(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        await _shown(album)
        album.service.pause()
        stopped = await _shown(album)
        assert not stopped.advancing  # said before mpv has answered
        assert abs(await _worst_error_ms(album, 1.0, "paused")) < _MAX_ERROR_MS
        still = await _shown(album)
        assert still.at(time.monotonic() + 5) == still.elapsed_ms
        album.service.resume()
        async with asyncio.timeout(5):
            while not (await _shown(album)).advancing:
                await asyncio.sleep(0.005)
        assert abs(await _worst_error_ms(album, 2.0, "resumed")) < _MAX_ERROR_MS


@pytest.mark.parametrize("paused", [False, True])
async def test_a_step_never_shows_the_place_in_the_last_track(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch, paused: bool
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        await album.play_past(4.0)
        if paused:
            album.service.pause()
        album.service.advance()
        seen: list[int] = []
        until = time.monotonic() + 2.0
        while time.monotonic() < until:
            status = album.service.status()
            on_second = status.now_playing is not None and status.now_playing.index == 2
            if on_second and status.position is not None:
                seen.append(status.position.at(time.monotonic()))
            await asyncio.sleep(0)
        assert seen
        assert max(seen) < 2_500
        assert (await _shown(album)).advancing is not paused
        assert abs(await _worst_error_ms(album, 1.0, "stepped")) < _MAX_ERROR_MS


async def test_a_killed_mpv_has_no_position_until_the_track_plays_again(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with playing(tmp_path, socket, monkeypatch) as album:
        await album.play_past(4.0)
        pid = await album.read("pid")
        assert isinstance(pid, int)
        os.kill(pid, signal.SIGKILL)
        killed = time.monotonic()
        async with asyncio.timeout(5):
            while album.service.status().position is not None:
                await asyncio.sleep(0.001)
        gone_ms = (time.monotonic() - killed) * 1000
        logger.info("killed: no position after %.0f ms", gone_ms)
        async with asyncio.timeout(5):
            while (fault := album.service.status().playback_error) is None:
                await asyncio.sleep(0.001)
        assert fault.reason == "mpv crashed; restarting"
        assert album.service.status().position is None
        again = await _shown(album)
        assert again.at(time.monotonic()) < 2_000  # from the start of the track
        await album.play_past(0.5)
        assert abs(await _worst_error_ms(album, 1.0, "restarted")) < _MAX_ERROR_MS
        await _pause_mpv_itself(album)
