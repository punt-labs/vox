from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from subprocess import CompletedProcess
from typing import TYPE_CHECKING
from unittest.mock import patch
from uuid import uuid4

import pytest

from punt_vox.daemon.workers.broker_reaper import BrokerReaper
from punt_vox.daemon.workers.broker_sweep import BrokerSweep
from punt_vox.daemon.workers.command import WorkerCommand
from punt_vox.daemon.workers.command_timeout import WorkerCommandTimeoutError
from punt_vox.daemon.workers.environment import WorkerEnvironment
from punt_vox.daemon.workers.pane_exit_timeout import PaneExitTimeoutError
from punt_vox.daemon.workers.reaper import WorkerReaper, _Reaped
from punt_vox.daemon.workers.records import WorkerRecords
from punt_vox.daemon.workers.startup_probes import StartupProbes
from punt_vox.daemon.workers.tmux import TmuxWorkerProvider

if TYPE_CHECKING:
    from pathlib import Path

UNCHECKED_ONE = (
    "1 of 1 tmux sessions were not checked (budget ran out or tmux did not answer)"
)


def test_reaper_keeps_worker_when_tmux_owner_cannot_be_verified(tmp_path: Path) -> None:
    records = WorkerRecords(tmp_path / "workers")
    worker = str(uuid4())
    session = f"vox-worker-{worker}"
    with (
        patch(
            "punt_vox.daemon.workers.reaper.WorkerCommand.run",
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
        "punt_vox.daemon.workers.reaper.WorkerCommand.run",
        side_effect=RuntimeError("Worker tmux operation failed"),
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == ("orphan session cleanup did not run (RuntimeError)",)


def test_report_names_a_broker_cleanup_that_did_not_run(tmp_path: Path) -> None:
    records = WorkerRecords(tmp_path / "workers")
    with (
        patch(
            "punt_vox.daemon.workers.reaper.WorkerCommand.run",
            return_value=CompletedProcess([], 0, ""),
        ),
        patch.object(BrokerReaper, "run", side_effect=PermissionError),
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
            "punt_vox.daemon.workers.reaper.WorkerCommand.run",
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
        "punt_vox.daemon.workers.reaper.WorkerCommand.run",
        return_value=CompletedProcess([], 0, "personal\n"),
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.finished()


def test_report_names_a_list_sessions_failure_that_is_not_an_absent_server(
    tmp_path: Path,
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    broken = CompletedProcess([], 1, "", "protocol version mismatch")
    with patch("punt_vox.daemon.workers.reaper.WorkerCommand.run", return_value=broken):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == (
        "tmux list-sessions failed (rc=1): protocol version mismatch",
    )


def test_an_absent_tmux_server_is_a_finished_cleanup(tmp_path: Path) -> None:
    records = WorkerRecords(tmp_path / "workers")
    absent = CompletedProcess([], 1, "", "no server running on /tmp/tmux-1/vox-workers")
    with patch("punt_vox.daemon.workers.reaper.WorkerCommand.run", return_value=absent):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.finished()


def test_a_tmux_error_reading_the_owner_is_not_a_checked_session(
    tmp_path: Path,
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    handle = f"vox-worker-{uuid4()}"
    with (
        patch(
            "punt_vox.daemon.workers.reaper.WorkerCommand.run",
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
            "punt_vox.daemon.workers.reaper.WorkerCommand.run",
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
            "punt_vox.daemon.workers.reaper.WorkerCommand.run",
            side_effect=[CompletedProcess([], 0, "\n".join(handles)), *owners],
        ),
        patch.object(
            TmuxWorkerProvider, "stop", side_effect=[ValueError("bad record"), None]
        ) as stop,
        patch.object(BrokerReaper, "run", return_value=BrokerSweep()) as brokers,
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
        "punt_vox.daemon.workers.reaper.WorkerCommand.run",
        side_effect=[CompletedProcess([], 0, handle), TimeoutError("budget")],
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == (UNCHECKED_ONE,)


ABSENT = CompletedProcess([], 1, "", "no server running on /tmp/tmux-1/vox-workers")


def test_a_broker_that_cannot_be_removed_is_reported_without_its_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    records = WorkerRecords(tmp_path / "workers")
    prefix = WorkerEnvironment.broker_prefix(records.namespace)
    broker = tmp_path / f"{prefix}4194999-abcdefgh"
    broker.mkdir(mode=0o700)
    broker.chmod(0o700)
    (broker / "socket").write_text("not a socket")
    with patch("punt_vox.daemon.workers.reaper.WorkerCommand.run", return_value=ABSENT):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == ("1 abandoned broker could not be removed (OSError)",)
    assert str(tmp_path) not in " ".join(report.problems)


def test_a_removable_abandoned_broker_is_a_finished_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    records = WorkerRecords(tmp_path / "workers")
    prefix = WorkerEnvironment.broker_prefix(records.namespace)
    broker = tmp_path / f"{prefix}4194999-abcdefgh"
    broker.mkdir(mode=0o700)
    broker.chmod(0o700)
    with patch("punt_vox.daemon.workers.reaper.WorkerCommand.run", return_value=ABSENT):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.finished()
    assert not broker.exists()
    assert os.getuid() == broker.parent.stat().st_uid


def _one_orphan(records: WorkerRecords) -> list[CompletedProcess[str]]:
    worker = uuid4()
    return [
        CompletedProcess([], 0, f"vox-worker-{worker}"),
        CompletedProcess([], 0, f"VOX_WORKER_OWNER={records.namespace}:{worker}"),
    ]


def test_a_stop_that_ran_out_of_budget_is_unconfirmed_not_failed(
    tmp_path: Path,
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    with (
        patch(
            "punt_vox.daemon.workers.reaper.WorkerCommand.run",
            side_effect=_one_orphan(records),
        ),
        patch.object(TmuxWorkerProvider, "stop", side_effect=PaneExitTimeoutError),
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == (
        "1 orphan sessions were stopped but their exit was not confirmed",
    )


def test_a_stop_cut_off_by_the_probe_budget_is_unconfirmed_not_failed(
    tmp_path: Path,
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    with (
        patch(
            "punt_vox.daemon.workers.reaper.WorkerCommand.run",
            side_effect=_one_orphan(records),
        ),
        patch.object(TmuxWorkerProvider, "stop", side_effect=TimeoutError),
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == (
        "1 orphan sessions were stopped but their exit was not confirmed",
    )


def test_the_list_sessions_diagnostic_is_logged_sanitized_and_bounded(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    noisy = "bad\x1b[31m thing " + "x" * 500 + "\nsecond line"
    broken = CompletedProcess([], 1, "", noisy)
    with patch("punt_vox.daemon.workers.reaper.WorkerCommand.run", return_value=broken):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    reason = report.problems[0].partition(": ")[2]
    assert reason.startswith("bad[31m thing x")
    assert len(reason) == 80
    assert "\x1b" not in report.problems[0]
    assert "second line" not in report.problems[0]
    assert "bad[31m thing x" in caplog.text
    assert "x" * 81 not in caplog.text


def _dead_broker(tmp_path: Path, records: WorkerRecords) -> Path:
    prefix = WorkerEnvironment.broker_prefix(records.namespace)
    broker = tmp_path / f"{prefix}4194999-abcdefgh"
    broker.mkdir(mode=0o700)
    broker.chmod(0o700)
    return broker


def test_a_probe_error_on_a_broker_owner_is_unchecked_not_a_failed_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    records = WorkerRecords(tmp_path / "workers")
    broker = _dead_broker(tmp_path, records)
    with (
        patch("punt_vox.daemon.workers.reaper.WorkerCommand.run", return_value=ABSENT),
        patch(
            "punt_vox.daemon.workers.broker_reaper.os.kill", side_effect=PermissionError
        ),
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == ("1 abandoned broker owner(s) could not be probed",)
    assert broker.exists()


def test_a_tmux_command_timeout_is_an_unconfirmed_stop_like_a_budget_timeout(
    tmp_path: Path,
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    with (
        patch(
            "punt_vox.daemon.workers.reaper.WorkerCommand.run",
            side_effect=_one_orphan(records),
        ),
        patch.object(TmuxWorkerProvider, "stop", side_effect=WorkerCommandTimeoutError),
    ):
        report = WorkerReaper.run(records, TmuxWorkerProvider())

    assert report.problems == (
        "1 orphan sessions were stopped but their exit was not confirmed",
    )


def test_a_timed_out_tmux_subprocess_raises_the_command_timeout_error() -> None:
    expired = subprocess.TimeoutExpired(["tmux"], 1.0)
    with (
        patch("punt_vox.daemon.workers.command.subprocess.run", side_effect=expired),
        pytest.raises(WorkerCommandTimeoutError),
    ):
        WorkerCommand("list-sessions").run(check=False)


def test_the_broker_scan_stops_at_the_cleanup_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    records = WorkerRecords(tmp_path / "workers")
    broker = _dead_broker(tmp_path, records)

    sweep = StartupProbes.run(lambda: BrokerReaper.run(records.namespace), 0.0)

    assert sweep.report().problems == (
        "abandoned broker scan was cut off by the cleanup budget",
    )
    assert broker.exists()


def test_a_stop_still_running_at_the_deadline_is_unconfirmed_not_unchecked(
    tmp_path: Path,
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    release = threading.Event()

    def blocked(_handle: str) -> None:
        release.wait(10)

    with (
        patch(
            "punt_vox.daemon.workers.reaper.WorkerCommand.run",
            side_effect=_one_orphan(records),
        ),
        patch.object(TmuxWorkerProvider, "stop", side_effect=blocked),
        patch.object(BrokerReaper, "run", return_value=BrokerSweep()),
    ):
        try:
            report = StartupProbes.run(
                lambda: WorkerReaper.run(records, TmuxWorkerProvider()), 0.3
            )
        finally:
            release.set()

    assert report.problems == (
        "1 orphan sessions were stopped but their exit was not confirmed",
    )


@pytest.mark.parametrize(
    ("failure", "outcome"),
    [
        (PaneExitTimeoutError("pane"), "STOP_UNCONFIRMED"),
        (TimeoutError("late"), "STOP_UNCONFIRMED"),
        (WorkerCommandTimeoutError("tmux"), "STOP_UNCONFIRMED"),
        (RuntimeError("boom"), "STOP_FAILED"),
    ],
)
def test_reap_session_classifies_a_stop_failure(
    tmp_path: Path, failure: Exception, outcome: str
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    progress: dict[str, _Reaped] = {}
    with (
        patch(
            "punt_vox.daemon.workers.reaper.WorkerCommand.run",
            side_effect=_one_orphan(records)[1:],
        ),
        patch.object(WorkerReaper, "_orphan", return_value=True),
        patch.object(TmuxWorkerProvider, "stop", side_effect=failure),
    ):
        WorkerReaper._reap_session(  # pyright: ignore[reportPrivateUsage]
            records, TmuxWorkerProvider(), "vox-worker-x", progress
        )

    assert progress["vox-worker-x"].name == outcome
