from __future__ import annotations

from subprocess import CompletedProcess
from typing import TYPE_CHECKING
from unittest.mock import patch
from uuid import uuid4

from punt_vox.voxd.workers.reaper import WorkerReaper
from punt_vox.voxd.workers.records import WorkerRecords
from punt_vox.voxd.workers.tmux import TmuxWorkerProvider

if TYPE_CHECKING:
    from pathlib import Path


def test_reaper_keeps_worker_when_tmux_owner_cannot_be_verified(tmp_path: Path) -> None:
    records = WorkerRecords(tmp_path / "workers")
    worker = str(uuid4())
    session = f"vox-worker-{worker}"
    with (
        patch(
            "punt_vox.voxd.workers.reaper.WorkerCommand.run",
            side_effect=[
                CompletedProcess([], 0, session),
                CompletedProcess(
                    [], 1, f"VOX_WORKER_OWNER={records.namespace}:{worker}"
                ),
            ],
        ) as command,
        patch.object(TmuxWorkerProvider, "stop") as stop,
    ):
        WorkerReaper.run(records, TmuxWorkerProvider())

    assert command.call_count == 2
    stop.assert_not_called()


def test_report_names_a_session_cleanup_that_did_not_run(tmp_path: Path) -> None:
    records = WorkerRecords(tmp_path / "workers")
    with patch(
        "punt_vox.voxd.workers.reaper.WorkerCommand.run",
        side_effect=RuntimeError("Worker tmux operation failed"),
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == ("orphan session cleanup did not run (RuntimeError)",)


def test_report_names_a_broker_cleanup_that_did_not_run(tmp_path: Path) -> None:
    records = WorkerRecords(tmp_path / "workers")
    with (
        patch(
            "punt_vox.voxd.workers.reaper.WorkerCommand.run",
            return_value=CompletedProcess([], 0, ""),
        ),
        patch.object(WorkerReaper, "reap_brokers", side_effect=PermissionError),
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == ("broker cleanup did not run (PermissionError)",)


def test_report_counts_an_orphan_that_could_not_be_stopped(tmp_path: Path) -> None:
    records = WorkerRecords(tmp_path / "workers")
    worker = str(uuid4())
    handle = f"vox-worker-{worker}"
    owner = f"VOX_WORKER_OWNER={records.namespace}:{worker}"
    with (
        patch(
            "punt_vox.voxd.workers.reaper.WorkerCommand.run",
            side_effect=[
                CompletedProcess([], 0, handle),
                CompletedProcess([], 0, owner),
            ],
        ),
        patch.object(TmuxWorkerProvider, "stop", side_effect=RuntimeError),
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == ("1 orphan sessions could not be stopped",)


def test_report_is_empty_when_every_session_was_checked(tmp_path: Path) -> None:
    records = WorkerRecords(tmp_path / "workers")
    with patch(
        "punt_vox.voxd.workers.reaper.WorkerCommand.run",
        return_value=CompletedProcess([], 0, "personal\n"),
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.finished()
