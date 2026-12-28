"""Every way voxd ends a call names its reason in the log and the trace."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast
from uuid import uuid4

import pytest
from websockets.asyncio.server import serve

from punt_vox.daemon.voice_agent.trace import EventTrace
from punt_vox.daemon.voice_call.active_call import ActiveCall
from punt_vox.daemon.voice_call.handlers import _SHUTDOWN_END_TIMEOUT_S

from ._call_rpc import call_rpc
from .fakes import FakePlayback, FakeWorkers, LatePlayback
from .test_call import (
    _END_CALL_ACK,
    _LOOPBACK,
    _METADATA,
    _audio,
    _Connector,
    _handlers,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from websockets.asyncio.server import ServerConnection

    from punt_vox.daemon.voice_call.handlers import CallHandlers

_LOGGER = "punt_vox.daemon.voice_call.call_log"


@pytest.fixture(autouse=True)
def _log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=_LOGGER)


@asynccontextmanager
async def _held_call(
    tmp_path: Path, **start: object
) -> AsyncGenerator[tuple[CallHandlers, dict[str, object]]]:
    """Yield handlers and the status of a live call whose agent never hangs up."""

    async def peer(socket: ServerConnection) -> None:
        await socket.recv()
        await socket.send(json.dumps(_METADATA))
        # The agent never hangs up; the daemon does. Reading keeps the socket's
        # bounded queue from filling with caller audio, which would stall its
        # close handshake.
        async for _ in socket:
            pass

    pcm = tmp_path / "turn.pcm"
    pcm.write_bytes(bytes(640))
    async with serve(peer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        handlers = _handlers(
            FakeWorkers(),
            FakePlayback(),
            tmp_path / "calls",
            connector=_Connector(f"ws://127.0.0.1:{port}/convai?s=1"),
            opener=_LOOPBACK,
        )
        started = await call_rpc(
            handlers,
            {
                "type": "call_start",
                "call_id": uuid4().hex,
                "script": [{"pcm_path": str(pcm), "pause_s": 60}],
                **start,
            },
        )
        yield handlers, cast("dict[str, object]", started["result"])


def _end_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == _LOGGER and r.getMessage().startswith("Call ended: ")
    ]


def _last_trace_row(status: dict[str, object]) -> dict[str, object]:
    rows = Path(str(status["trace"])).read_text().splitlines()
    return cast("dict[str, object]", json.loads(rows[-1]))


async def _until_end_line(
    handlers: CallHandlers, caplog: pytest.LogCaptureFixture
) -> dict[str, object]:
    """Return the call's status once the daemon has logged its end.

    The status reads ended before the end line is written, so a test that
    reads the log waits for the line, not for the state.
    """
    while not _end_lines(caplog):
        await asyncio.sleep(0.01)
    return cast(
        "dict[str, object]",
        (await call_rpc(handlers, {"type": "call_status"}))["result"],
    )


async def test_a_call_with_a_max_duration_ends_itself_and_says_why(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async with (
        asyncio.timeout(10),
        _held_call(tmp_path, max_duration=0.3) as (
            handlers,
            started,
        ),
    ):
        assert started["state"] == "live"
        ended = await _until_end_line(handlers, caplog)
    assert ended["state"] == "ended"
    (line,) = _end_lines(caplog)
    assert ", reason max-duration," in line, line
    assert _last_trace_row(ended)["detail"] == {
        "outcome": "ended by caller, 0 tool calls",
        "reason": "max-duration",
    }


async def test_a_stop_is_the_reason_when_the_caller_ends_the_call(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async with (
        asyncio.timeout(10),
        _held_call(tmp_path, max_duration=60) as (
            handlers,
            _,
        ),
    ):
        stopped = cast(
            "dict[str, object]",
            (await call_rpc(handlers, {"type": "call_stop"}))["result"],
        )
    (line,) = _end_lines(caplog)
    assert ", reason stop," in line, line
    assert _last_trace_row(stopped)["detail"] == {
        "outcome": "ended by caller, 0 tool calls",
        "reason": "stop",
    }


async def test_the_daemon_stopping_ends_a_live_call_with_that_reason(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async with asyncio.timeout(10), _held_call(tmp_path) as (handlers, started):
        await asyncio.to_thread(handlers.end_for_shutdown)
        status = cast(
            "dict[str, object]",
            (await call_rpc(handlers, {"type": "call_status"}))["result"],
        )
    assert status["state"] == "ended"
    (line,) = _end_lines(caplog)
    assert ", reason daemon-shutdown," in line, line
    assert _last_trace_row(started)["detail"] == {
        "outcome": "ended by caller, 0 tool calls",
        "reason": "daemon-shutdown",
    }


async def test_the_daemon_stopping_with_no_call_is_a_no_op(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    handlers = _handlers(FakeWorkers(), FakePlayback(), tmp_path)
    await asyncio.to_thread(handlers.end_for_shutdown)
    assert _end_lines(caplog) == []


async def test_a_call_with_no_limit_keeps_running_until_it_is_stopped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async with asyncio.timeout(10), _held_call(tmp_path) as (handlers, _):
        try:
            await asyncio.sleep(0.5)
            status = cast(
                "dict[str, object]",
                (await call_rpc(handlers, {"type": "call_status"}))["result"],
            )
            still_live = status["state"] == "live" and _end_lines(caplog) == []
        finally:
            await call_rpc(handlers, {"type": "call_stop"})
        assert still_live, status
    (line,) = _end_lines(caplog)
    assert ", reason stop," in line, line


async def test_a_connect_timeout_is_the_reason_when_the_agent_never_answers(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("punt_vox.daemon.voice_call.handlers._CONNECT_TIMEOUT_S", 0.3)

    async def peer(socket: ServerConnection) -> None:
        await socket.recv()  # No metadata ever comes back.
        await socket.wait_closed()

    pcm = tmp_path / "turn.pcm"
    pcm.write_bytes(bytes(640))
    async with asyncio.timeout(10), serve(peer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        handlers = _handlers(
            FakeWorkers(),
            FakePlayback(),
            tmp_path / "calls",
            connector=_Connector(f"ws://127.0.0.1:{port}/convai?s=1"),
            opener=_LOOPBACK,
        )
        reply = await call_rpc(
            handlers,
            {"type": "call_start", "script": [{"pcm_path": str(pcm)}]},
        )
        status = cast("dict[str, object]", reply["result"])
        await _until_end_line(handlers, caplog)
    assert status["state"] == "failed"
    (line,) = _end_lines(caplog)
    assert ", reason connect-timeout," in line, line
    detail = cast("dict[str, object]", _last_trace_row(status)["detail"])
    assert detail["reason"] == "connect-timeout"


async def test_an_agent_hanging_up_near_the_limit_keeps_the_real_end_and_departs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The limit lands while the last reply plays out: it must not cut that short."""

    async def peer(socket: ServerConnection) -> None:
        await socket.recv()
        await socket.send(json.dumps(_METADATA))
        await socket.send(_audio(b"\x01\x00" * 8, 1))
        # Closing is the agent hanging up.

    pcm = tmp_path / "turn.pcm"
    pcm.write_bytes(bytes(640))
    playback = LatePlayback()
    playback.play_out_s = 0.6
    async with asyncio.timeout(10), serve(peer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        handlers = _handlers(
            FakeWorkers(),
            playback,
            tmp_path / "calls",
            connector=_Connector(f"ws://127.0.0.1:{port}/convai?s=1"),
            opener=_LOOPBACK,
        )
        await call_rpc(
            handlers,
            {
                "type": "call_start",
                "script": [{"pcm_path": str(pcm)}],
                "max_duration": 0.3,
            },
        )
        await _until_end_line(handlers, caplog)
    (line,) = _end_lines(caplog)
    assert ", reason " not in line, line
    assert (tmp_path / "calls" / "departure.json").is_file()


async def test_an_acknowledged_end_call_with_the_peer_open_still_hits_the_limit(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The agent said it would hang up but the provider kept the conversation open."""

    async def peer(socket: ServerConnection) -> None:
        await socket.recv()
        await socket.send(json.dumps(_METADATA))
        await socket.send(json.dumps(_END_CALL_ACK))
        async for _ in socket:  # Open until the daemon closes it.
            pass

    pcm = tmp_path / "turn.pcm"
    pcm.write_bytes(bytes(640))
    async with asyncio.timeout(20), serve(peer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        handlers = _handlers(
            FakeWorkers(),
            FakePlayback(),
            tmp_path / "calls",
            connector=_Connector(f"ws://127.0.0.1:{port}/convai?s=1"),
            opener=_LOOPBACK,
        )
        await call_rpc(
            handlers,
            {
                "type": "call_start",
                "script": [{"pcm_path": str(pcm), "pause_s": 60}],
                "max_duration": 0.3,
            },
        )
        ended = await _until_end_line(handlers, caplog)
    (line,) = _end_lines(caplog)
    assert ", reason max-duration," in line, line
    # The limit ended it, not the agent: a handoff must not be sealed complete.
    assert ended["ended_by"] == "caller"
    assert _last_trace_row(ended)["detail"] == {
        "outcome": "ended by caller, 0 tool calls",
        "reason": "max-duration",
    }


def test_shutdown_waits_up_to_thirty_seconds_for_the_last_reply_to_drain() -> None:
    assert _SHUTDOWN_END_TIMEOUT_S == 30.0


async def test_shutdown_that_outlasts_its_wait_logs_the_call_and_returns(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    interrupted = asyncio.Event()

    async def slow(
        _active: ActiveCall, _call_id: object = None, *, reason: str = "stop"
    ) -> None:
        del reason
        try:
            await asyncio.sleep(1)
        except asyncio.CancelledError:
            interrupted.set()
            raise

    caplog.set_level(logging.WARNING)
    monkeypatch.setattr(
        "punt_vox.daemon.voice_call.handlers._SHUTDOWN_END_TIMEOUT_S", 0.2
    )
    async with asyncio.timeout(10), _held_call(tmp_path) as (handlers, started):
        monkeypatch.setattr(ActiveCall, "cancel", slow)
        await asyncio.to_thread(handlers.end_for_shutdown)
        monkeypatch.undo()
        await call_rpc(handlers, {"type": "call_stop"})
    assert f"Call {started['call_id']} did not end within" in caplog.text
    # Expiry stops the wait for good: nothing keeps ending the call behind the
    # daemon's teardown.
    assert interrupted.is_set()


async def test_shutdown_never_raises_whatever_ending_the_call_does(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def explode(
        _active: ActiveCall, _call_id: object = None, *, reason: str = "stop"
    ) -> None:
        raise RuntimeError(reason)

    caplog.set_level(logging.WARNING)
    async with asyncio.timeout(10), _held_call(tmp_path) as (handlers, started):
        monkeypatch.setattr(ActiveCall, "cancel", explode)
        await asyncio.to_thread(handlers.end_for_shutdown)
        monkeypatch.undo()
        await call_rpc(handlers, {"type": "call_stop"})
    assert str(started["call_id"]) in caplog.text


async def test_a_call_cannot_start_once_shutdown_began(tmp_path: Path) -> None:
    pcm = tmp_path / "turn.pcm"
    pcm.write_bytes(bytes(640))
    handlers = _handlers(FakeWorkers(), FakePlayback(), tmp_path)
    await asyncio.to_thread(handlers.end_for_shutdown)
    reply = await call_rpc(
        handlers, {"type": "call_start", "script": [{"pcm_path": str(pcm)}]}
    )
    assert "shutting down" in str(reply["message"]), reply
    assert (await call_rpc(handlers, {"type": "call_status"}))["result"] == {
        "state": "idle"
    }


async def test_a_trace_that_cannot_take_the_summary_does_not_fail_the_ending(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level(logging.WARNING)
    record = EventTrace.record

    def refuse(
        self: EventTrace, direction: str, event: str, detail: dict[str, object]
    ) -> None:
        if event == "call_end":
            raise ValueError("I/O operation on closed file.")
        record(self, direction, event, detail)

    monkeypatch.setattr(EventTrace, "record", refuse)
    async with asyncio.timeout(10), _held_call(tmp_path) as (handlers, _):
        await call_rpc(handlers, {"type": "call_stop"})
    assert "Call trace summary not written (ValueError)" in caplog.text
    assert "Call task ended with" not in caplog.text
