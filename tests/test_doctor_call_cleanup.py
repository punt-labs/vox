"""The doctor row that reports the daemon's startup cleanup."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from punt_vox.client.daemon_control import DaemonControl
from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.setup.doctor_call_cleanup import WorkerCleanupCheck


def test_cleanup_check_passes_when_startup_cleanup_finished() -> None:
    with patch.object(DaemonControl, "request", return_value={"problems": []}) as rpc:
        result = WorkerCleanupCheck().run()

    assert rpc.call_args.args == ("cleanup",)
    assert result.status_kind == "pass"
    assert result.message == "Worker cleanup: finished at daemon start"


def test_cleanup_check_warns_with_each_step_that_did_not_run() -> None:
    reply = {"problems": ["orphan session cleanup did not run (RuntimeError)", "x"]}
    with patch.object(DaemonControl, "request", return_value=reply):
        result = WorkerCleanupCheck().run()

    assert result.status_kind == "warn"
    assert not result.required
    assert result.message == (
        "Worker cleanup: orphan session cleanup did not run (RuntimeError); x"
    )


def test_cleanup_check_names_the_restart_when_the_daemon_predates_the_rpc() -> None:
    error = VoxdProtocolError("unknown message type: worker_cleanup")
    with patch.object(DaemonControl, "request", side_effect=error):
        result = WorkerCleanupCheck().run()

    assert result.status_kind == "warn"
    assert "vox daemon restart" in result.message


@pytest.mark.parametrize("reply", ["x", {"problems": "x"}, {"problems": [1]}])
def test_cleanup_check_warns_on_a_malformed_reply(reply: object) -> None:
    with patch.object(DaemonControl, "request", return_value=reply):
        result = WorkerCleanupCheck().run()

    assert result.status_kind == "warn"
    assert result.message.startswith("Worker cleanup: worker cleanup reply")
