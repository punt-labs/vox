"""A two-track album played by the real service through a real, silent mpv.

mpv runs on a socket of its own in a temporary directory and plays to the null
audio device, so nothing sounds and the daemon's mpv is never touched. A second
connection to that socket reads mpv's own position in the file.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

import pytest
from _playback_rate import Reading
from programs.conftest import QuietProducer, make_creations, seed_album

from levels import meter
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.mpv.mpv_launcher import MpvLauncher
from punt_vox.daemon.programs.service import ProgramService
from punt_vox.daemon.programs.sleeper import RealSleeper

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

__all__ = [
    "ALBUM",
    "MAX_WAIT_S",
    "PLAYED_S",
    "TRACK_S",
    "SilentAlbum",
    "playing",
    "serving",
]

ALBUM = AlbumId("a3f1c9")

TRACK_S = 30.0
"""The length of each track."""

PLAYED_S = 1.5
"""How far into the first track mpv has played when a test gets the album."""

MAX_WAIT_S = 0.03
"""The longest wait for mpv's answer that still tells when it was measured."""

_TRIES = 5
"""How often a position is read before mpv is said to be too slow."""


@final
class SilentAlbum:
    """A two-track album playing in a private mpv, observed through its socket."""

    __slots__ = ("_socket", "service")
    _socket: Path
    service: ProgramService

    def __new__(cls, service: ProgramService, socket: Path) -> Self:
        self = super().__new__(cls)
        self.service = service
        self._socket = socket
        return self

    async def read(self, name: str) -> object:
        """Return mpv's property ``name``, or ``None`` while it has no value."""
        return await self.command("get_property", name)

    async def command(self, *words: str | bool) -> object:
        """Send mpv a command of the test's own and return the data of its answer."""
        reader, writer = await asyncio.open_unix_connection(str(self._socket))
        try:
            ask = {"command": words, "request_id": 7}
            writer.write(json.dumps(ask).encode() + b"\n")
            await writer.drain()
            while line := await reader.readline():
                reply: dict[str, object] = json.loads(line)
                if reply.get("request_id") == 7:
                    return reply.get("data")
        finally:
            writer.close()
        pytest.fail("mpv closed its socket")

    async def position(self) -> float:
        """Return the seconds played of the loaded file, or ``inf`` with none loaded.

        A file loaded paused reads slightly below zero: mpv subtracts the audio
        its device has buffered.
        """
        at = await self.read("time-pos")
        return at if isinstance(at, float) else math.inf

    async def reading(self) -> Reading:
        """Return the position with the clock before and after it was read.

        A busy machine may hold up an answer, so one that took too long is asked
        for again. The test fails when every one did.
        """
        waits: list[float] = []
        for _ in range(_TRIES):
            asked = time.monotonic()
            position = await self.position()
            answered = time.monotonic()
            if answered - asked <= MAX_WAIT_S:
                return Reading(asked, position, answered)
            waits.append(round(answered - asked, 3))
        pytest.fail(
            f"too slow to judge: mpv's answers took {waits} s, over {MAX_WAIT_S} s each"
        )

    async def check_shown(self, within: float) -> None:
        """Fail unless the status shows where mpv is, give or take *within* seconds."""
        heard = await self.reading()
        position = self.service.status().position
        assert position is not None, "the status shows no position"
        least, most = (position.at(t) / 1000 for t in (heard.asked, heard.answered))
        assert least - within <= heard.position <= most + within, (
            f"the status shows {least} to {most} s, and mpv is elsewhere: {heard}"
        )

    async def play_past(self, seconds: float) -> None:
        """Wait until mpv has played ``seconds`` of the loaded file."""
        async with asyncio.timeout(20):
            while not seconds <= await self.position() < math.inf:
                await asyncio.sleep(0.05)


@asynccontextmanager
async def serving(
    root: Path, socket: Path, monkeypatch: pytest.MonkeyPatch, *output: str
) -> AsyncGenerator[ProgramService]:
    """Run the service over the album, its mpv started with the *output* flags."""
    meter.require("mpv")
    locator = seed_album(root, 1, 2, album_id=ALBUM.value)
    for track in (root / locator).rglob("*.mp3"):
        meter.tone(track, TRACK_S, -12)
    flags = MpvLauncher._flags

    def silent(launcher: MpvLauncher) -> list[str]:
        return [*flags(launcher), *output]

    monkeypatch.setattr(MpvLauncher, "_flags", silent)
    service = ProgramService(
        make_creations(QuietProducer()),
        FilesystemProgramStore(root),
        root,
        RealSleeper(),
        MpvEngine.production(socket),
    )
    jobs = [asyncio.ensure_future(job()) for job in service.lifetime_jobs()]
    try:
        yield service
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await asyncio.sleep(0.2)  # let the loop reap the mpv it just ended


@asynccontextmanager
async def playing(
    root: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[SilentAlbum]:
    """Play a real two-track album through the service, mpv and the null device."""
    async with serving(root, socket, monkeypatch, "--ao=null") as service:
        service.replay_album(ALBUM)
        async with asyncio.timeout(20):
            while service.status().now_playing is None or not socket.exists():
                await asyncio.sleep(0.05)
        album = SilentAlbum(service, socket)
        await album.play_past(PLAYED_S)
        yield album
