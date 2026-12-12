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

from punt_vox.voxd.voice_call.call_limit import CallLimit

from .fakes import FakePlayback, FakeWorkers
from .test_call import _LOOPBACK, _METADATA, _Connector, _handlers, _rpc

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from websockets.asyncio.server import ServerConnection

    from punt_vox.voxd.voice_call.handlers import CallHandlers

_LOGGER = "punt_vox.voxd.voice_call.call_log"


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
        await socket.wait_closed()  # The agent never hangs up; the daemon does.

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
        started = await _rpc(
            handlers,
            {
                "type": "call_start_scoped",
                "call_id": uuid4().hex,
                "script": [{"pcm_path": str(pcm)}],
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
        "dict[str, object]", (await _rpc(handlers, {"type": "call_status"}))["result"]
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
            (await _rpc(handlers, {"type": "call_stop"}))["result"],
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
            (await _rpc(handlers, {"type": "call_status"}))["result"],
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


@pytest.mark.parametrize("bad", [0, -5, "soon", True, 86_401, float("nan")])
async def test_an_unusable_max_duration_refuses_the_call(
    tmp_path: Path, bad: object
) -> None:
    handlers = _handlers(FakeWorkers(), FakePlayback(), tmp_path)
    reply = await _rpc(
        handlers, {"type": "call_start", "script": [], "max_duration": bad}
    )
    assert "max_duration" in str(reply["message"]), reply
    assert (await _rpc(handlers, {"type": "call_status"}))["result"] == {
        "state": "idle"
    }


@pytest.mark.parametrize(
    ("msg", "seconds"),
    [({}, None), ({"max_duration": 5}, 5.0), ({"max_duration": 0.5}, 0.5)],
)
def test_the_limit_reads_the_requests_seconds(
    msg: dict[str, object], seconds: float | None
) -> None:
    assert CallLimit.from_wire(msg).seconds == seconds
