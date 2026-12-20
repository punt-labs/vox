"""The ``music play`` reply describes what plays: one album by name, or a radio.

Each test drives the ``mic:music play`` verbs (:class:`ReplayVerbs`) through the
real client parser (:class:`ProgramClient` over a :class:`CommandChannel`) into
the real ``program_select`` handler over a real :class:`ProgramService` on disk.
Only the socket is replaced: the transport hands each frame straight to the
handler and parses the reply with the client's frame decoder. The marquee
picks the last phrase of each pool, so the radio fallback under test is the
one this bug printed, ``radio mode — full crate``.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Any, Self, cast, final

from programs.conftest import make_service, seed_album

from punt_vox.client.command import CommandChannel
from punt_vox.client.exchange import VoxdExchange
from punt_vox.client.programs import ProgramClient
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.daemon.programs.album_list_reader import AlbumListReader
from punt_vox.daemon.programs.list_handler import ListHandler
from punt_vox.daemon.programs.select_handler import SelectHandler
from punt_vox.mcp.music_args import MusicArgs
from punt_vox.mcp.music_phrases import MusicMarquee
from punt_vox.mcp.music_replay import ReplayVerbs
from punt_vox.mcp.vibe_command import MusicPreference

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.websockets import WebSocket

    from punt_vox.client.transport import VoxdTransport
    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.core.types.programs.control import (
        CommandOutcome,
        ProgramSummary,
        SelectionRequest,
    )
    from punt_vox.daemon.programs.service import ProgramService


@final
class _Frames:
    """Collect the one frame the handler sends back."""

    __slots__ = ("sent",)
    sent: list[dict[str, object]]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.sent = []
        return self

    async def send_json(self, payload: dict[str, object]) -> None:
        self.sent.append(payload)


type _Handler = Callable[[dict[str, object], WebSocket], Awaitable[None]]


@final
class _HandlerTransport:
    """A transport that answers ``program_select``/``program_list`` from voxd.

    Each reply is parsed by the client's own frame decoder, so a daemon
    ``error`` frame raises the rejection a real socket would.
    """

    __slots__ = ("_handlers",)
    _handlers: dict[str, _Handler]

    def __new__(cls, service: ProgramService) -> Self:
        self = super().__new__(cls)
        self._handlers = {
            "program_select": SelectHandler(service),
            "program_list": ListHandler(service, AlbumListReader()),
        }
        return self

    # Any: the reply is the daemon's JSON object, as the real transport returns.
    async def send_and_recv(
        self, msg: dict[str, object], timeout: float
    ) -> dict[str, Any]:
        frames = _Frames()
        await self._handlers[str(msg["type"])](msg, cast("WebSocket", frames))
        return VoxdExchange.decode(json.dumps(frames.sent[0]))


@final
class _SelectGateway:
    """The sync gateway ``ReplayVerbs`` calls, over the in-process wire."""

    __slots__ = ("_client",)
    _client: ProgramClient

    def __new__(cls, service: ProgramService) -> Self:
        self = super().__new__(cls)
        transport = cast("VoxdTransport", _HandlerTransport(service))
        self._client = ProgramClient(CommandChannel(transport))
        return self

    def select(self, request: SelectionRequest) -> CommandOutcome:
        return asyncio.run(self._client.select(request))

    def catalog(self) -> tuple[ProgramSummary, ...]:
        return asyncio.run(self._client.catalog())


def _last(pool: Sequence[str]) -> str:
    return pool[-1]


def _reply(service: ProgramService, args: MusicArgs) -> dict[str, object]:
    gateway = cast("ProgramGateway", _SelectGateway(service))
    verbs = ReplayVerbs(
        lambda: gateway,
        lambda: MusicPreference(VibeTraceLog.default()),
        MusicMarquee(_last),
    )
    return cast("dict[str, object]", json.loads(verbs.play(args)))


def _play(service: ProgramService, args: MusicArgs) -> str:
    return str(_reply(service, args)["message"])


_FOCUS = "focus-beats"
_DARK = "bbbbbb"


@final
class _Crate:
    """A service over two seeded albums, and what each one's locator is."""

    __slots__ = ("locators", "service")
    service: ProgramService
    locators: dict[str, str]

    def __new__(cls, root: Path) -> Self:
        self = super().__new__(cls)
        focus = seed_album(root, 1, 2, style="trance", vibe="calm", name=_FOCUS)
        dark = seed_album(root, 1, style="trance", vibe="dark", album_id=_DARK)
        self.locators = {_FOCUS: focus, _DARK: dark}
        self.service = make_service(root)
        return self

    def playing(self) -> frozenset[str]:
        """Apply the queued switch and return the albums now backing playback."""
        asyncio.run(self.service.run_once())
        return self.service.active_backing_locators()

    def only(self, key: str) -> frozenset[str]:
        return frozenset({self.locators[key]})


def _service(root: Path) -> ProgramService:
    return _Crate(root).service


def test_play_by_id_names_the_album(tmp_path: Path) -> None:
    crate = _Crate(tmp_path / "programs")
    reply = _play(crate.service, MusicArgs(subcommand="play", album_id="a3f1c9"))
    assert reply == "♪ Playing focus-beats."
    assert crate.playing() == crate.only(_FOCUS)


def test_play_by_saved_name_names_the_album(tmp_path: Path) -> None:
    crate = _Crate(tmp_path / "programs")
    reply = _play(crate.service, MusicArgs(subcommand="play", album_id=_FOCUS))
    assert reply == "♪ Playing focus-beats."
    assert crate.playing() == crate.only(_FOCUS)


def test_play_by_padded_name_names_the_stored_album(tmp_path: Path) -> None:
    crate = _Crate(tmp_path / "programs")
    args = MusicArgs(subcommand="play", album_id="  focus-beats  ")
    reply = _play(crate.service, args)
    assert reply == "♪ Playing focus-beats."
    assert crate.playing() == crate.only(_FOCUS)


def test_bare_play_after_play_by_name_replays_that_album(tmp_path: Path) -> None:
    crate = _Crate(tmp_path / "programs")
    _play(crate.service, MusicArgs(subcommand="play", album_id=_DARK))
    crate.playing()
    _play(crate.service, MusicArgs(subcommand="play", album_id=_FOCUS))
    crate.playing()
    reply = _play(crate.service, MusicArgs(subcommand="play"))
    assert reply == "♪ Playing focus-beats."
    assert crate.playing() == crate.only(_FOCUS)


def test_bare_play_names_the_replayed_album(tmp_path: Path) -> None:
    crate = _Crate(tmp_path / "programs")
    _play(crate.service, MusicArgs(subcommand="play", album_id="a3f1c9"))
    crate.playing()
    reply = _play(crate.service, MusicArgs(subcommand="play"))
    assert reply == "♪ Playing focus-beats."
    assert crate.playing() == crate.only(_FOCUS)


def test_bare_play_names_the_last_of_several_plays(tmp_path: Path) -> None:
    service = _service(tmp_path / "programs")
    _play(service, MusicArgs(subcommand="play", album_id="a3f1c9"))
    first = _play(service, MusicArgs(subcommand="play", album_id="bbbbbb"))
    reply = _play(service, MusicArgs(subcommand="play"))
    assert first.startswith("♪ Playing dark-trance-")
    assert reply == first


def test_bare_play_with_no_history_keeps_its_error(tmp_path: Path) -> None:
    service = _service(tmp_path / "programs")
    reply = _reply(service, MusicArgs(subcommand="play"))
    head, saved, *rows = str(reply["error"]).splitlines()
    assert head == "no album played yet; specify an album by id, name, or style/vibe"
    assert saved == "saved albums:"
    assert "  focus-beats [a3f1c9] — 2/2 part(s) [music]" in rows
    assert any("[bbbbbb]" in row for row in rows)


def test_style_radio_keeps_the_crate_line(tmp_path: Path) -> None:
    service = _service(tmp_path / "programs")
    reply = _play(service, MusicArgs(subcommand="play", style="trance"))
    assert reply == "♪ radio mode — full crate"


def test_vibe_radio_keeps_the_crate_line(tmp_path: Path) -> None:
    service = _service(tmp_path / "programs")
    reply = _play(service, MusicArgs(subcommand="play", vibe="calm"))
    assert reply == "♪ radio mode — full crate"
