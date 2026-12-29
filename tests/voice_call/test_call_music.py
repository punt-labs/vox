"""Exercise music and call RPCs through their shared daemon wiring."""

from __future__ import annotations

import asyncio
import functools
import json
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from programs.conftest import QuietProducer, seed_album
from starlette.websockets import WebSocket
from websockets.asyncio.server import serve

from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.handler_registry import HandlerRegistry
from punt_vox.daemon.health import DaemonHealth
from punt_vox.daemon.music_player.music_event_receiver import MusicEventReceiver
from punt_vox.daemon.music_player.player_view import PlayerView
from punt_vox.daemon.music_player.presenter_ports import ScenePresenter
from punt_vox.daemon.music_player.transport_row import TransportRow
from punt_vox.daemon.music_player.window_look import WindowLook
from punt_vox.daemon.music_player.wire import CONTROL_KEY, MusicTopic
from punt_vox.daemon.output_discard import OutputDiscard
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.mpv.mpv_program_player import MpvProgramPlayer
from punt_vox.daemon.programs.wiring import ProgramSubsystem
from punt_vox.daemon.synthesis import SynthesisPipeline
from punt_vox.daemon.synthesis_backend import SynthesisBackend
from punt_vox.daemon.system_playback_host import SystemPlaybackHost
from punt_vox.daemon.voice_agent import Conversation
from punt_vox.daemon.voice_agent.fault import ConvAIError
from punt_vox.daemon.voice_call.agent_operations import AgentOperations
from punt_vox.daemon.workers.handlers import WorkerHandlers
from punt_vox.daemon.workers.wiring import WorkerSubsystem

from .fakes import FakeWorkers

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from websockets.asyncio.server import ServerConnection

    from punt_vox.daemon.voice_agent.contracts import ClientTool

    type _Rpc = Callable[..., Awaitable[dict[str, object]]]


@pytest.mark.parametrize(
    ("initial", "outcome"),
    [
        ("playing", "local"),
        ("playing", "remote"),
        ("playing", "failed"),
        ("playing", "pause during call"),
        ("paused", "local"),
        ("stopped replay", "local"),
    ],
)
async def test_call_music_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, initial: str, outcome: str
) -> None:
    connecting = asyncio.Event()
    connect = asyncio.Event()
    hangup = asyncio.Event()
    resumed = asyncio.Event()
    pcm = tmp_path / "turn.pcm"
    pcm.write_bytes(bytes(640))
    seed_album(tmp_path, 1)
    programs = ProgramSubsystem(
        tmp_path,
        QuietProducer(),
        MpvEngine.production(tmp_path / "mpv.sock"),
        DaemonSettings,
    )
    playback = PlaybackQueue(SystemPlaybackHost())
    workers = FakeWorkers()
    monkeypatch.setattr(WorkerSubsystem, "recover", Mock(return_value=workers))
    monkeypatch.setattr(WorkerSubsystem, "policy", Mock(return_value=workers))
    monkeypatch.setattr(WorkerHandlers, "handlers", Mock(return_value={}))
    monkeypatch.setattr("punt_vox.daemon.call_composition.calls_dir", lambda: tmp_path)
    monkeypatch.setattr(AgentOperations, "prepare", AsyncMock())
    pause_player = Mock()
    resume_player = Mock(side_effect=resumed.set)
    monkeypatch.setattr(MpvProgramPlayer, "pause", pause_player)
    monkeypatch.setattr(MpvProgramPlayer, "resume", resume_player)
    monkeypatch.setattr(
        Conversation, "open", functools.partial(Conversation.open, allow_loopback=True)
    )

    async def peer(socket: ServerConnection) -> None:
        await socket.recv()
        await socket.send(
            json.dumps(
                {
                    "type": "conversation_initiation_metadata",
                    "conversation_initiation_metadata_event": {
                        "conversation_id": "conv_call",
                        "agent_output_audio_format": "pcm_16000",
                        "user_input_audio_format": "pcm_16000",
                    },
                }
            )
        )
        await hangup.wait()

    async with asyncio.timeout(20), serve(peer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]

        async def dial(
            _agent: AgentOperations, _tools: tuple[ClientTool, ...]
        ) -> tuple[str, tuple[str, ...]]:
            connecting.set()
            await connect.wait()
            if outcome == "failed":
                raise ConvAIError("agent provisioning failed")
            return f"ws://127.0.0.1:{port}/convai", ()

        monkeypatch.setattr(AgentOperations, "connection", dial)
        routes = HandlerRegistry(
            synthesis=SynthesisPipeline(
                backend=SynthesisBackend(),
                discards=OutputDiscard,
                playback_mutex=playback.mutex,
            ),
            playback=playback,
            programs=programs,
            health=DaemonHealth(playback, lambda: 0, 0),
        ).build()

        call_id = uuid4().hex

        async def rpc(kind: str, **fields: object) -> dict[str, object]:
            if kind in ("call_start", "call_stop"):
                fields = {"call_id": call_id, **fields}
            ws = AsyncMock(spec=WebSocket)
            await routes[kind]({"type": kind, "id": "r", **fields}, ws)
            return cast("dict[str, object]", ws.send_json.call_args.args[0])

        await _start_music(initial, programs, rpc)

        baseline = programs.service.status()
        async with asyncio.TaskGroup() as group:
            start = group.create_task(
                rpc("call_start", script=[{"pcm_path": str(pcm)}])
            )
            await connecting.wait()
            pause_player.assert_called_once()
            resume_player.assert_not_called()
            assert programs.service.status().paused == (
                not initial.startswith("stopped")
            )
            connect.set()
            started = await start
            if outcome == "pause during call":
                _pause_from_the_window(programs)
                pause_player.assert_called_once()
                resume_player.assert_not_called()
            if outcome != "failed":
                await _end_the_call(outcome, rpc, hangup, resumed)

    if outcome == "failed":
        assert "agent provisioning failed" in str(started)
    else:
        assert cast("dict[str, object]", started["result"])["state"] == "live"
    if outcome == "pause during call":
        assert programs.service.status().paused
        resume_player.assert_not_called()
    else:
        assert programs.service.status() == baseline
        assert resume_player.call_count == (0 if initial == "paused" else 1)


async def _start_music(initial: str, programs: ProgramSubsystem, rpc: _Rpc) -> None:
    """Play the seeded album, then leave it paused or stopped when *initial* says."""
    await rpc("program_select", album_id="a3f1c9")
    await programs.service.run_once()
    if initial == "paused":
        await rpc("program_pause")
    elif initial.startswith("stopped"):
        await rpc("program_stop")
        await programs.service.run_once()


def _pause_from_the_window(programs: ProgramSubsystem) -> None:
    """Click pause in the window, which offers it because the user did not pause."""
    view = PlayerView.idle().following(
        programs.service.status(user_pause_only=True),
        programs.service.catalog_albums(),
    )
    regions = TransportRow(view, WindowLook()).to_dict()["regions"]
    assert isinstance(regions, list)
    (pause,) = [region["id"] for region in regions if region["id"] == "pause"]
    presenter = Mock(spec=ScenePresenter)
    window = MusicEventReceiver(programs.service, presenter)
    window.receive(MusicTopic.CONTROL, {CONTROL_KEY: pause})
    presenter.present_transport_failure.assert_not_called()


async def _end_the_call(
    outcome: str, rpc: _Rpc, hangup: asyncio.Event, resumed: asyncio.Event
) -> None:
    """Hang up from the agent's side ("remote") or from vox's, and see it ended."""
    if outcome == "remote":
        hangup.set()
        await resumed.wait()
        reply = await rpc("call_status")
    else:
        reply = await rpc("call_stop")
        hangup.set()
    assert cast("dict[str, object]", reply["result"])["state"] == "ended"
