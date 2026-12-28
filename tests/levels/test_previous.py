"""Previous on the first track, through the real player and a real, silent mpv.

mpv runs on a socket of its own in a temporary directory and plays to the null
audio device, so nothing sounds and the daemon's mpv is never touched. A second
connection to that socket reads mpv's own position in the file.
"""

from __future__ import annotations

import asyncio
import json
import math
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

import pytest
from programs.conftest import QuietProducer, make_creations, seed_album

from levels import meter
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.mpv.mpv_launcher import MpvLauncher
from punt_vox.daemon.programs.service import ProgramService
from punt_vox.daemon.programs.sleeper import RealSleeper

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Iterator

pytestmark = pytest.mark.levels

_ALBUM = "a3f1c9"
_PLAYED_S = 1.5
"""How far into the track mpv plays before the test presses Previous."""


@final
class _SilentAlbum:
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
        reader, writer = await asyncio.open_unix_connection(str(self._socket))
        try:
            ask = {"command": ["get_property", name], "request_id": 7}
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

    async def play_past(self, seconds: float) -> None:
        """Wait until mpv has played ``seconds`` of the loaded file."""
        async with asyncio.timeout(20):
            while not seconds <= await self.position() < math.inf:
                await asyncio.sleep(0.05)

    async def restart(self) -> float:
        """Press Previous; return the first position mpv reports from the reload."""
        before = await self.position()
        assert _PLAYED_S <= before < math.inf
        assert self.service.prev() is True
        async with asyncio.timeout(10):
            while (at := await self.position()) >= before:
                await asyncio.sleep(0.02)
        return at


@pytest.fixture
def socket() -> Iterator[Path]:
    """Return a path short enough for a Unix socket, which ``tmp_path`` may not be."""
    with tempfile.TemporaryDirectory(prefix="mpv-") as directory:
        yield Path(directory) / "s"


@asynccontextmanager
async def _playing(
    root: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[_SilentAlbum]:
    """Play a real two-track album through the service, mpv and the null device."""
    meter.require("mpv")
    locator = seed_album(root, 1, 2, album_id=_ALBUM)
    for track in (root / locator).rglob("*.mp3"):
        meter.tone(track, 30.0, -12)
    flags = MpvLauncher._flags

    def silent(launcher: MpvLauncher) -> list[str]:
        return [*flags(launcher), "--ao=null"]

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
        service.replay_album(AlbumId(_ALBUM))
        async with asyncio.timeout(20):
            while service.status().now_playing is None or not socket.exists():
                await asyncio.sleep(0.05)
        album = _SilentAlbum(service, socket)
        await album.play_past(_PLAYED_S)
        yield album
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await asyncio.sleep(0.2)  # let the loop reap the mpv it just ended


async def test_previous_on_the_first_track_plays_it_from_the_start(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _playing(tmp_path, socket, monkeypatch) as album:
        assert await album.read("current-ao") == "null"  # nothing sounds
        assert await album.restart() < 1.0
        assert await album.read("filename") == "001.mp3"
        await album.play_past(0.5)  # and it plays on


async def test_a_paused_album_stays_paused_at_the_start(
    tmp_path: Path, socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _playing(tmp_path, socket, monkeypatch) as album:
        assert album.service.pause() is True
        assert await album.restart() < 0.2
        await asyncio.sleep(0.5)
        assert await album.position() < 0.2  # not playing on
        assert await album.read("pause") is True
        assert await album.read("filename") == "001.mp3"
