from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import replace
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from starlette.testclient import TestClient
from test_workers import FakeWorkerProvider, TrivialProfile, _registry

from punt_vox.daemon.bare_app import DaemonApp
from punt_vox.daemon.hook_sessions import HookContextStore
from punt_vox.daemon.workers.actor import WorkerActor
from punt_vox.daemon.workers.cleanup_handlers import CleanupHandlers
from punt_vox.daemon.workers.reaper import WorkerReaper
from punt_vox.daemon.workers.records import WorkerRecords
from punt_vox.daemon.workers.start_request import WorkerStart
from punt_vox.daemon.workers.startup_probes import StartupProbes
from punt_vox.daemon.workers.tmux import TmuxWorkerProvider
from punt_vox.daemon.workers.wiring import WorkerSubsystem

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.applications import Starlette


def test_worker_records_load_once_during_recovery() -> None:
    with (
        patch.object(WorkerRecords, "load", return_value=[]) as load,
        patch.object(WorkerReaper, "run"),
    ):
        WorkerSubsystem.recover(
            HookContextStore(), WorkerSubsystem.policy(), CleanupHandlers()
        )
        load.assert_called_once_with(strict=False)


def test_daemon_shutdown_is_bounded_and_leaves_unfinished_cleanup_pending(
    tmp_path: Path,
) -> None:
    """Shutdown waits a short grace period, and an interrupted cleanup stays owed.

    Each worker's cleanup runs on its own lane, so both start at once; the
    daemon must still stop within its bound while both block, and the
    records on disk keep ``cleanup_pending`` until a job actually finishes.
    """
    provider = FakeWorkerProvider()
    registry = _registry(tmp_path, provider)
    one, two = (
        registry.start(
            WorkerStart(task, str(tmp_path), provider="fake", harness="test")
        )
        for task in ("one", "two")
    )
    provider.alive = False
    started = {one.worktree: threading.Event(), two.worktree: threading.Event()}
    release = threading.Event()

    def cleanup(path: Path) -> None:
        started[str(path)].set()
        assert release.wait(3)

    with (
        patch.object(TrivialProfile, "cleanup", side_effect=cleanup),
        patch.object(WorkerSubsystem, "recover", return_value=WorkerActor(registry)),
    ):
        try:
            with TestClient(DaemonApp().app()):
                registry.list()
                assert all(event.wait(1) for event in started.values())
                before_shutdown = time.monotonic()
            assert time.monotonic() - before_shutdown < 1.0
            saved = {r.id: r for r in WorkerRecords(tmp_path / "workers").load()}
            assert saved[one.id].last_report["cleanup_pending"]
            assert saved[two.id].last_report["cleanup_pending"]
        finally:
            release.set()


def _rpc_health(app: Starlette) -> None:
    with TestClient(app).websocket_connect("/ws") as websocket:
        websocket.send_json({"type": "health", "id": "health"})
        response = websocket.receive_json()
    assert response["type"] == response["id"] == "health"


def test_worker_recovery_failure_keeps_health_playback_and_ordinary_hooks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with patch.object(WorkerRecords, "load", side_effect=OSError("disk unavailable")):
        app = DaemonApp().app()
    _rpc_health(app)
    with TestClient(app).websocket_connect("/ws") as websocket:
        for request, expected in (
            ({"type": "program_status"}, "program_status"),
            (
                {
                    "type": "hook_event",
                    "payload": {
                        "session_id": "ordinary",
                        "hook_event_name": "SessionStart",
                        "relay_seq": 1,
                    },
                },
                "hook_event_accepted",
            ),
            ({"type": "worker_list"}, "error"),
            ({"type": "worker_hook_admission"}, "error"),
        ):
            websocket.send_json({"id": "test", **request})
            response = websocket.receive_json()
            assert response["type"] == expected
            if expected == "error":
                assert "Worker startup recovery failed" in response["message"]
    assert "Worker startup recovery failed" in caplog.text


async def test_daemon_starts_within_budget_despite_multiple_stalled_probes(
    tmp_path: Path,
) -> None:
    """Startup runs both probes at once and leaves them behind while they stall.

    The limits are wide so a loaded machine meets them: the real budget is pinned
    by value, and the probes stall for twice as long as startup is given.
    """
    assert pytest.approx(1.8) == StartupProbes.RECOVERY_BUDGET_S
    registry = _registry(tmp_path, FakeWorkerProvider())
    records = WorkerRecords(tmp_path / "workers")
    for task in ("one", "two"):
        worker = registry.start(
            WorkerStart(task, str(tmp_path), provider="fake", harness="test")
        )
        records.save(replace(worker, provider="tmux"))
    simultaneous = threading.Barrier(2)
    release = threading.Event()

    def stalled(_handle: str) -> bool:
        simultaneous.wait(timeout=20)
        assert release.wait(30)
        return False

    with (
        patch("punt_vox.daemon.workers.wiring.user_state_dir", return_value=tmp_path),
        patch.object(TmuxWorkerProvider, "status", side_effect=stalled) as status,
        patch.object(TmuxWorkerProvider, "stop") as stop,
    ):
        try:
            async with asyncio.timeout(15):
                app = await asyncio.to_thread(DaemonApp().app)
                assert status.call_count == 2
                await asyncio.to_thread(_rpc_health, app)
        finally:
            release.set()
        assert all(record.state != "exited" for record in records.load())
        stop.assert_not_called()
