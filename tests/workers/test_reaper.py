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

    import pytest

UNCHECKED_ONE = (
    "1 of 1 tmux sessions were not checked (budget ran out or tmux did not answer)"
)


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


def test_report_names_a_list_sessions_failure_that_is_not_an_absent_server(
    tmp_path: Path,
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    broken = CompletedProcess([], 1, "", "protocol version mismatch")
    with patch("punt_vox.voxd.workers.reaper.WorkerCommand.run", return_value=broken):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == ("tmux list-sessions failed (rc=1)",)


def test_an_absent_tmux_server_is_a_finished_cleanup(tmp_path: Path) -> None:
    records = WorkerRecords(tmp_path / "workers")
    absent = CompletedProcess([], 1, "", "no server running on /tmp/tmux-1/vox-workers")
    with patch("punt_vox.voxd.workers.reaper.WorkerCommand.run", return_value=absent):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.finished()


def test_a_tmux_error_reading_the_owner_is_not_a_checked_session(
    tmp_path: Path,
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    handle = f"vox-worker-{uuid4()}"
    with (
        patch(
            "punt_vox.voxd.workers.reaper.WorkerCommand.run",
            side_effect=[
                CompletedProcess([], 0, handle),
                CompletedProcess([], 1, "", "server exited unexpectedly"),
            ],
        ),
        patch.object(TmuxWorkerProvider, "stop") as stop,
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    stop.assert_not_called()
    assert report.problems == (UNCHECKED_ONE,)


def test_a_session_without_the_owner_variable_is_checked_and_left_alone(
    tmp_path: Path,
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    handle = f"vox-worker-{uuid4()}"
    with (
        patch(
            "punt_vox.voxd.workers.reaper.WorkerCommand.run",
            side_effect=[
                CompletedProcess([], 0, handle),
                CompletedProcess([], 1, "", "unknown variable: VOX_WORKER_OWNER"),
            ],
        ),
        patch.object(TmuxWorkerProvider, "stop") as stop,
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    stop.assert_not_called()
    assert report.finished()


def test_any_failure_on_one_handle_still_reaps_the_rest_and_the_brokers(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    ids = (uuid4(), uuid4())
    handles = [f"vox-worker-{worker_id}" for worker_id in ids]
    owners = [
        CompletedProcess([], 0, f"VOX_WORKER_OWNER={records.namespace}:{worker_id}")
        for worker_id in ids
    ]
    with (
        patch(
            "punt_vox.voxd.workers.reaper.WorkerCommand.run",
            side_effect=[CompletedProcess([], 0, "\n".join(handles)), *owners],
        ),
        patch.object(
            TmuxWorkerProvider, "stop", side_effect=[ValueError("bad record"), None]
        ) as stop,
        patch.object(WorkerReaper, "reap_brokers") as brokers,
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert [call.args[0] for call in stop.call_args_list] == handles
    brokers.assert_called_once_with(records.namespace)
    assert report.problems == ("1 orphan sessions could not be stopped",)
    assert "Traceback" in caplog.text


def test_a_session_cut_off_by_the_budget_is_not_checked_rather_than_unstoppable(
    tmp_path: Path,
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    handle = f"vox-worker-{uuid4()}"
    with patch(
        "punt_vox.voxd.workers.reaper.WorkerCommand.run",
        side_effect=[CompletedProcess([], 0, handle), TimeoutError("budget")],
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == (UNCHECKED_ONE,)
