"""The doctor's daemon request reduces connection failures to one line."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from punt_vox.core.client_errors import VoxdProtocolError, VoxdRefusedError
from punt_vox.setup.doctor_daemon_answer import DaemonAnswer


def test_a_refused_connection_reads_as_a_daemon_that_is_not_running() -> None:
    assert DaemonAnswer.reason(VoxdRefusedError("refused")) == "daemon not running"


def test_an_unknown_message_type_points_at_a_daemon_restart() -> None:
    reason = DaemonAnswer.reason(VoxdProtocolError("unknown message type: x"))

    assert reason.endswith("run vox daemon restart")


def test_another_protocol_error_is_shown_as_it_is() -> None:
    assert DaemonAnswer.reason(VoxdProtocolError("bad frame")) == "bad frame"


def test_fetch_returns_the_daemon_result() -> None:
    request = AsyncMock(return_value={"problems": []})
    with patch("punt_vox.setup.doctor_daemon_answer.DaemonControl") as control:
        control.return_value.request = request
        result = DaemonAnswer("worker", "cleanup", timeout=3.0).fetch()

    assert result == {"problems": []}
    request.assert_awaited_once_with("cleanup", timeout=3.0)
