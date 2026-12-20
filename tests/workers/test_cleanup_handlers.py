"""The worker_cleanup RPC reports what startup cleanup left undone."""

from __future__ import annotations

from contextlib import nullcontext
from unittest.mock import AsyncMock, patch

from starlette.websockets import WebSocket

from punt_vox.core.types.worker_cleanup import CleanupReport
from punt_vox.daemon.call_composition import CallComposition
from punt_vox.daemon.call_line import CallLine
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.system_playback_host import SystemPlaybackHost
from punt_vox.daemon.workers.cleanup_handlers import CleanupHandlers
from punt_vox.daemon.workers.wiring import WorkerSubsystem


async def _ask(handlers: CleanupHandlers) -> dict[str, object]:
    websocket = AsyncMock(spec=WebSocket)
    await handlers.handlers()["worker_cleanup"](
        {"type": "worker_cleanup", "id": "c"}, websocket
    )
    reply: dict[str, object] = websocket.send_json.call_args.args[0]
    return reply


async def test_cleanup_is_reported_pending_until_startup_records_it() -> None:
    reply = await _ask(CleanupHandlers())

    assert reply["result"] == CleanupReport.pending().to_wire()


async def test_recorded_problems_reach_the_client() -> None:
    handlers = CleanupHandlers()
    handlers.record(
        CleanupReport(("orphan session cleanup did not run (RuntimeError)",))
    )

    reply = await _ask(handlers)

    assert reply == {
        "type": "worker_result",
        "id": "c",
        "result": {"problems": ["orphan session cleanup did not run (RuntimeError)"]},
    }


def test_wire_round_trip_keeps_the_problems() -> None:
    report = CleanupReport(("a", "b"))

    assert CleanupReport.from_wire(report.to_wire()) == report


async def test_cleanup_route_stays_live_when_worker_recovery_fails() -> None:
    with patch.object(WorkerSubsystem, "recover", side_effect=RuntimeError("tmux")):
        routes = CallComposition(
            PlaybackQueue(SystemPlaybackHost()),
            hold_music=nullcontext,
            call_line=CallLine(),
        ).routes()
    websocket = AsyncMock(spec=WebSocket)

    await routes["worker_cleanup"]({"type": "worker_cleanup", "id": "c"}, websocket)

    reply = websocket.send_json.call_args.args[0]
    assert reply["result"] == {"problems": ["worker startup recovery failed"]}
