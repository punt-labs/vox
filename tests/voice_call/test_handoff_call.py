"""A briefed call through the daemon's handlers, against a real websocket peer."""

from __future__ import annotations

import asyncio
import base64
import functools
import json
import logging
import os
from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock

import pytest
from conversation_mode._mic_fakes import fake_sounddevice
from starlette.websockets import WebSocket
from websockets.asyncio.server import serve

from punt_vox.voxd.voice_agent.session import Conversation
from punt_vox.voxd.voice_call.agent_operations import AgentOperations
from punt_vox.voxd.voice_call.handlers import CallHandlers
from punt_vox.voxd.voice_call.launcher import CallLauncher
from punt_vox.voxd.voice_call.progress import ProgressEvents

from .fakes import FakePlayback, FakeWorkers, UnconfirmedPlayback

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from websockets.asyncio.server import ServerConnection

    from punt_vox.voxd.playback import PlaybackQueue
    from punt_vox.voxd.voice_call.contracts import ProjectAllowlist

_ID = "a1" * 16
_MARKER = "BRIEF-ONLY-MARKER-7731"
_METADATA = {
    "type": "conversation_initiation_metadata",
    "conversation_initiation_metadata_event": {
        "conversation_id": "conv_handoff",
        "agent_output_audio_format": "pcm_16000",
        "user_input_audio_format": "pcm_16000",
    },
}
_END_CALL = {
    "type": "agent_tool_response",
    "agent_tool_response": {
        "tool_name": "end_call",
        "tool_call_id": "end_1",
        "tool_type": "system",
        "is_error": False,
        "is_called": True,
        "event_id": 2,
    },
}
_LOOPBACK = functools.partial(Conversation.open, allow_loopback=True)
_QUESTIONS: list[dict[str, object]] = [
    {
        "id": "db",
        "ask": "Which database for the importer?",
        "options": [{"id": "A", "text": "Postgres"}, {"id": "B", "text": "SQLite"}],
    }
]


@pytest.fixture(autouse=True)
def _fake_microphone(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_sounddevice(monkeypatch)


class _Connector:
    def __init__(self, url: str) -> None:
        self.url = url

    def retire_stale(self) -> None:
        return None

    def connection(self, tools: object) -> tuple[str, tuple[str, ...]]:
        del tools
        return self.url, ("tool_a",)

    def teardown(self) -> None:
        return None


def _brief(questions: list[dict[str, object]] | None = None) -> dict[str, object]:
    return {
        "topic": "which database the importer should use",
        "background": f"We are building the importer. {_MARKER}",
        "questions": questions or [],
    }


def _note(call_id: str, **parameters: object) -> str:
    call = {
        "tool_call_id": call_id,
        "tool_name": "note_handoff",
        "parameters": parameters,
        "expects_response": True,
    }
    return json.dumps({"type": "client_tool_call", "client_tool_call": call})


def _agent_says(text: str) -> str:
    body = {"agent_response": text, "event_id": 3}
    return json.dumps({"type": "agent_response", "agent_response_event": body})


def _person_says(text: str) -> str:
    body = {"user_transcript": text, "event_id": 4}
    return json.dumps({"type": "user_transcript", "user_transcription_event": body})


def _audio(pcm: bytes, event_id: int) -> str:
    body = {"audio_base_64": base64.b64encode(pcm).decode(), "event_id": event_id}
    return json.dumps({"type": "audio", "audio_event": body})


def _handlers(
    playback: FakePlayback, trace_dir: Path, url: str, workers: FakeWorkers
) -> CallHandlers:
    launcher = CallLauncher(
        workers,
        cast("ProjectAllowlist", workers),
        cast("PlaybackQueue", playback),
        AgentOperations(_Connector(url)),
        progress=ProgressEvents(),
        hold_music=nullcontext,
        trace_dir=trace_dir,
        opener=_LOOPBACK,
    )
    return CallHandlers(launcher)


async def _rpc(handlers: CallHandlers, msg: dict[str, object]) -> dict[str, object]:
    ws = AsyncMock(spec=WebSocket)
    await handlers.handle({"id": "r", **msg}, ws)
    return cast("dict[str, object]", ws.send_json.call_args.args[0])


class _Run:
    """One call: the init payload the peer saw, the tool results, the final status."""

    def __init__(self) -> None:
        self.init: dict[str, Any] = {}
        self.results: list[dict[str, Any]] = []
        self.status: dict[str, object] = {}
        self.calls = Path()


async def _run(
    tmp_path: Path,
    peer: Callable[[ServerConnection, _Run], Awaitable[None]],
    brief: dict[str, object] | None,
    *,
    playback: FakePlayback | None = None,
    workers: FakeWorkers | None = None,
    stop_early: bool = False,
) -> _Run:
    run = _Run()
    run.calls = tmp_path / "calls"
    pcm = tmp_path / "turn.pcm"
    pcm.write_bytes(bytes(640))

    async def serve_peer(socket: ServerConnection) -> None:
        run.init = json.loads(await socket.recv())
        await socket.send(json.dumps(_METADATA))
        await peer(socket, run)

    async with asyncio.timeout(15), serve(serve_peer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        handlers = _handlers(
            playback or FakePlayback(),
            run.calls,
            f"ws://127.0.0.1:{port}/convai",
            workers or FakeWorkers(),
        )
        msg: dict[str, object] = {
            "type": "call_start",
            "script": [{"pcm_path": str(pcm)}],
        }
        if brief is not None:
            msg["brief"] = brief
        await _rpc(handlers, msg)
        while not stop_early:
            state = (await _rpc(handlers, {"type": "call_status"}))["result"]
            if cast("dict[str, object]", state)["state"] != "live":
                break
            await asyncio.sleep(0.01)
        run.status = cast(
            "dict[str, object]", (await _rpc(handlers, {"type": "call_stop"}))["result"]
        )
        run.handlers = handlers  # type: ignore[attr-defined]
    return run


async def _collect(socket: ServerConnection, run: _Run, count: int) -> None:
    while len(run.results) < count:
        message = json.loads(await socket.recv())
        if message.get("type") == "client_tool_result":
            run.results.append(message)


def _handoff(run: _Run) -> dict[str, Any]:
    return cast("dict[str, Any]", run.status["handoff"])


async def test_a_briefed_call_renders_the_brief_into_the_prompt_and_opens_on_the_topic(
    tmp_path: Path,
) -> None:
    async def peer(socket: ServerConnection, run: _Run) -> None:
        del socket, run

    run = await _run(tmp_path, peer, _brief(_QUESTIONS))
    override = run.init["conversation_config_override"]["agent"]
    assert _MARKER in override["prompt"]["prompt"]
    assert (
        "I have the notes on which database the importer should use"
        in (override["first_message"])
    )


async def test_the_agent_ending_a_fully_answered_briefed_call_reports_complete(
    tmp_path: Path,
) -> None:
    async def peer(socket: ServerConnection, run: _Run) -> None:
        await socket.send(_note("n1", kind="open", text="who owns the cutover?"))
        await _collect(socket, run, 1)
        await socket.send(json.dumps(_END_CALL))
        await socket.close(code=1000)

    run = await _run(tmp_path, peer, _brief())
    assert run.status["state"] == "ended"
    assert _handoff(run)["status"] == "complete"
    assert _handoff(run)["unresolved"] == [
        {"why": "open", "text": "who owns the cutover?"}
    ]
    assert str(run.status["call_id"]) in str(next(run.calls.glob("*.handoff.json")))


async def test_a_held_answer_confirmed_aloud_is_recorded_and_the_call_is_complete(
    tmp_path: Path,
) -> None:
    answer = {
        "kind": "answer",
        "text": "Postgres, for the importer",
        "question": "db",
        "choice": "A",
    }

    async def peer(socket: ServerConnection, run: _Run) -> None:
        await socket.send(_note("n1", **answer))
        await _collect(socket, run, 1)
        held = json.loads(run.results[0]["result"])
        await socket.send(_agent_says(held["voxd_readback"]))
        await socket.send(_person_says("yes"))
        await socket.send(_note("n2", **answer))
        await _collect(socket, run, 2)
        await socket.send(json.dumps(_END_CALL))
        await socket.close(code=1000)

    run = await _run(tmp_path, peer, _brief(_QUESTIONS))
    assert json.loads(run.results[0]["result"])["status"] == "awaiting_confirmation"
    assert json.loads(run.results[1]["result"]) == {"status": "recorded", "note": 1}
    handoff = _handoff(run)
    assert handoff["status"] == "complete"
    assert handoff["answers"][0]["choice"] == "A"


async def test_a_peer_hang_up_after_one_note_reports_partial_and_lists_the_unasked(
    tmp_path: Path,
) -> None:
    async def peer(socket: ServerConnection, run: _Run) -> None:
        await socket.send(_note("n1", kind="decision", text="Run nightly"))
        await _collect(socket, run, 1)
        await socket.close(code=1000)

    run = await _run(tmp_path, peer, _brief(_QUESTIONS))
    handoff = _handoff(run)
    assert handoff["status"] == "partial"
    assert (
        handoff["partial_reason"]
        == "the caller hung up before the agent closed the call"
    )
    assert [u["why"] for u in handoff["unresolved"]] == ["not discussed", "unconfirmed"]


async def test_a_failed_play_out_after_a_hang_up_is_partial_never_complete(
    tmp_path: Path,
) -> None:
    """The seal follows the play-out, which can fail a call after the agent ended it."""

    async def peer(socket: ServerConnection, run: _Run) -> None:
        del run
        await socket.send(_audio(b"\x01\x00" * 8, 1))
        await socket.send(json.dumps(_END_CALL))
        await socket.close(code=1000)

    run = await _run(tmp_path, peer, _brief(), playback=UnconfirmedPlayback())
    assert run.status["state"] == "failed"
    handoff = _handoff(run)
    assert handoff["status"] == "partial"
    assert str(handoff["partial_reason"]).startswith("the call failed: ")


async def test_a_stop_during_a_briefed_call_returns_a_sealed_partial_handoff(
    tmp_path: Path,
) -> None:
    async def peer(socket: ServerConnection, run: _Run) -> None:
        del run
        async for _ in socket:  # Hold the call open until the daemon hangs up.
            pass

    run = await _run(tmp_path, peer, _brief(_QUESTIONS), stop_early=True)
    handoff = _handoff(run)
    assert handoff["status"] == "partial"
    assert (
        handoff["partial_reason"]
        == "the caller hung up before the agent closed the call"
    )


async def test_an_unbriefed_call_has_no_handoff_and_refuses_notes(
    tmp_path: Path,
) -> None:
    async def peer(socket: ServerConnection, run: _Run) -> None:
        await socket.send(_note("n1", kind="open", text="x"))
        await _collect(socket, run, 1)
        await socket.close(code=1000)

    run = await _run(tmp_path, peer, None)
    assert "handoff" not in run.status
    assert "there are no notes to take on this call" in run.results[0]["result"]
    assert list(run.calls.glob("*.handoff.json")) == []


async def test_a_brief_only_marker_is_not_in_the_trace_the_log_or_the_handoff_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    async def peer(socket: ServerConnection, run: _Run) -> None:
        await socket.send(_note("n1", kind="open", text="spoken-note-text-1"))
        await _collect(socket, run, 1)
        await socket.send(json.dumps(_END_CALL))
        await socket.close(code=1000)

    run = await _run(tmp_path, peer, _brief())
    assert (
        _MARKER in run.init["conversation_config_override"]["agent"]["prompt"]["prompt"]
    )
    trace = Path(str(run.status["trace"])).read_text()
    (handoff_file,) = run.calls.glob("*.handoff.json")
    for kept in (trace, caplog.text, handoff_file.read_text()):
        assert _MARKER not in kept
        assert "spoken-note-text-1" not in kept or kept == handoff_file.read_text()
    assert "spoken-note-text-1" not in trace
    assert "spoken-note-text-1" not in caplog.text
    assert "spoken-note-text-1" in handoff_file.read_text()
    assert oct(handoff_file.stat().st_mode & 0o777) == "0o600"


async def test_a_handoff_file_older_than_14_days_is_pruned_when_a_call_starts(
    tmp_path: Path,
) -> None:
    calls = tmp_path / "calls"
    calls.mkdir()
    old = calls / "call-oldold.handoff.json"
    old.write_text("{}")
    os.utime(old, (1.0, 1.0))

    async def peer(socket: ServerConnection, run: _Run) -> None:
        del socket, run

    await _run(tmp_path, peer, _brief())
    assert not old.exists()


async def test_call_handoff_answers_by_call_id_from_memory_then_from_the_file(
    tmp_path: Path,
) -> None:
    async def peer(socket: ServerConnection, run: _Run) -> None:
        await socket.send(_note("n1", kind="decision", text="Run nightly"))
        await _collect(socket, run, 1)
        await socket.send(json.dumps(_END_CALL))
        await socket.close(code=1000)

    run = await _run(tmp_path, peer, _brief())
    call_id = str(run.status["call_id"])
    handlers = cast("CallHandlers", run.handlers)  # type: ignore[attr-defined]
    reply = await _rpc(handlers, {"type": "call_handoff", "call_id": call_id})
    assert cast("dict[str, Any]", reply["result"])["call_id"] == call_id
    other = await _rpc(handlers, {"type": "call_handoff", "call_id": _ID})
    assert f"no handoff was recorded for call {_ID}" in str(other["message"])


async def test_call_handoff_requires_a_call_id(tmp_path: Path) -> None:
    async def peer(socket: ServerConnection, run: _Run) -> None:
        del socket, run

    run = await _run(tmp_path, peer, _brief())
    handlers = cast("CallHandlers", run.handlers)  # type: ignore[attr-defined]
    reply = await _rpc(handlers, {"type": "call_handoff"})
    assert "call_id is required" in str(reply["message"])


def _start_worker(call_id: str) -> str:
    call = {
        "tool_call_id": call_id,
        "tool_name": "start_worker",
        "parameters": {"task": "fix x"},
        "expects_response": True,
    }
    return json.dumps({"type": "client_tool_call", "client_tool_call": call})


async def _first_turn_start(
    tmp_path: Path, brief: dict[str, object] | None
) -> tuple[_Run, FakeWorkers]:
    workers = FakeWorkers()

    async def peer(socket: ServerConnection, run: _Run) -> None:
        await socket.send(_start_worker("w1"))
        await _collect(socket, run, 1)
        await socket.close(code=1000)

    return await _run(tmp_path, peer, brief, workers=workers), workers


async def test_a_briefed_call_holds_start_worker_for_a_yes_from_its_first_turn(
    tmp_path: Path,
) -> None:
    run, workers = await _first_turn_start(tmp_path, _brief())
    assert json.loads(run.results[0]["result"])["status"] == "awaiting_confirmation"
    assert workers.started == []


async def test_an_unbriefed_call_starts_the_worker_as_before(
    tmp_path: Path,
) -> None:
    run, workers = await _first_turn_start(tmp_path, None)
    assert "status" not in json.loads(run.results[0]["result"])
    assert workers.started == [("fix x", "/repo")]


async def test_a_held_answer_and_its_readback_stay_out_of_the_trace_and_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    said = "Postgres-with-spoken-words-9"
    answer = {"kind": "answer", "text": said, "question": "db", "choice": "A"}

    async def peer(socket: ServerConnection, run: _Run) -> None:
        await socket.send(_note("n1", **answer))
        await _collect(socket, run, 1)
        held = json.loads(run.results[0]["result"])
        await socket.send(_agent_says(held["voxd_readback"]))
        await socket.send(_person_says("yes"))
        await socket.send(_note("n2", **answer))
        await _collect(socket, run, 2)
        await socket.send(json.dumps(_END_CALL))
        await socket.close(code=1000)

    run = await _run(tmp_path, peer, _brief(_QUESTIONS))
    trace = Path(str(run.status["trace"])).read_text()
    (handoff_file,) = run.calls.glob("*.handoff.json")
    assert said in handoff_file.read_text()
    for kept in (trace, caplog.text):
        assert said not in kept
        assert "Record this answer" not in kept
        assert _MARKER not in kept
