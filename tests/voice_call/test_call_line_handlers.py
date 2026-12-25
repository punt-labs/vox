"""The call handlers keep the call line true: live from start, idle after stop."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock

import pytest
from starlette.websockets import WebSocket
from websockets.asyncio.server import serve

from punt_vox.daemon.call_line import CallDroppedError, CallLine
from punt_vox.daemon.chimes import ChimeResolver
from punt_vox.daemon.dedup import ChimeDedup
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.playback_result import PlaybackResult
from punt_vox.daemon.system_handlers import ChimeHandler
from punt_vox.daemon.system_playback_host import SystemPlaybackHost

from ._call_rpc import call_rpc
from .fakes import FakePlayback, FakeWorkers
from .test_call import _METADATA, _Connector, _handlers

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from websockets.asyncio.server import ServerConnection

pytestmark = pytest.mark.asyncio


async def _ask_for_a_chime(chime: ChimeHandler) -> list[dict[str, object]]:
    ws = AsyncMock(spec=WebSocket)
    await chime({"signal": "done"}, ws)
    return [cast("dict[str, object]", c.args[0]) for c in ws.send_json.call_args_list]


async def test_a_chime_is_dropped_between_call_start_and_stop_and_plays_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    played: list[Path] = []

    async def _play(
        self: PlaybackQueue, path: Path, claim: Callable[[], bool] | None = None
    ) -> None:
        if claim is not None and not claim():  # As the real player does.
            raise CallDroppedError
        played.append(path)
        self.record(PlaybackResult(path, 0, 1.0, ""))

    monkeypatch.setattr(PlaybackQueue, "play_audio", _play)

    async def peer(socket: ServerConnection) -> None:
        await socket.recv()
        await socket.send(json.dumps(_METADATA))
        await socket.wait_closed()

    pcm = tmp_path / "turn.pcm"
    pcm.write_bytes(bytes(640))
    line, queue = CallLine(), PlaybackQueue(SystemPlaybackHost())
    chime = ChimeHandler(
        chimes=ChimeResolver(),
        chime_dedup=ChimeDedup(),
        playback=queue,
        call_line=line,
    )
    consumer = asyncio.create_task(queue.consumer())
    try:
        async with asyncio.timeout(15), serve(peer, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            handlers = _handlers(
                FakeWorkers(),
                FakePlayback(),
                tmp_path / "calls",
                connector=_Connector(f"ws://127.0.0.1:{port}/convai"),
                line=line,
            )
            before = line.live
            script = [{"pcm_path": str(pcm), "pause_s": 0.1}]
            await call_rpc(handlers, {"type": "call_start", "script": script})
            started = line.live
            during = await _ask_for_a_chime(chime)

            await call_rpc(handlers, {"type": "call_stop"})
            stopped = not line.live
            after = await _ask_for_a_chime(chime)
    finally:
        consumer.cancel()
    assert (before, started, stopped) == (False, True, True)
    assert [frame["type"] for frame in during] == ["done"]
    assert during[0]["dropped"] == "voice_call"
    assert [frame["type"] for frame in after] == ["playing", "done"]
    assert len(played) == 1
