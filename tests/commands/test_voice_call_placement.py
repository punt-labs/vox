"""CallPlacement places and follows one call under a single stop guard."""

from __future__ import annotations

import asyncio
import os
import signal
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock, patch

import pytest
import typer

from punt_vox.cli.commands.voice_call_detach import DetachSignalError, StopSignals
from punt_vox.cli.commands.voice_call_follow import CallFollower
from punt_vox.cli.commands.voice_call_placement import CallPlacement
from punt_vox.cli.commands.voice_call_status import CallStatusView
from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdProtocolError,
    VoxdRefusedError,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from punt_vox.cli.commands.voice_call_control import CallControl

_ID = "abc123"
_TERM = 128 + signal.SIGTERM


def _status(
    state: str, call_id: str = _ID, handoff: str | None = None
) -> CallStatusView:
    wire: dict[str, object] = {
        "state": state,
        "call_id": call_id,
        "transcript": [],
        "tool_calls": [],
    }
    if handoff is not None:
        wire["handoff"] = {"status": handoff}
    return CallStatusView(wire)


class _Control:
    """A voxd that answers each request with the next scripted reply.

    A reply that is an exception is raised; a callable is called first, so a
    test can deliver a signal in the middle of a request. The last reply
    repeats.
    """

    def __init__(self, *replies: object) -> None:
        self._replies = list(replies)
        self.sent: list[str] = []

    async def request(self, operation: str, **fields: object) -> CallStatusView:
        del fields
        self.sent.append(operation)
        reply = self._replies.pop(0) if len(self._replies) > 1 else self._replies[0]
        if callable(reply):
            reply = cast("Callable[[], object]", reply)()
            await asyncio.sleep(0.05)  # Let the loop deliver the signal it was sent.
        if isinstance(reply, BaseException):
            raise reply
        return cast("CallStatusView", reply)


def _place(control: _Control) -> None:
    follower = CallFollower(cast("CallControl", control), 0.0)
    CallPlacement(cast("CallControl", control), follower, _ID).run({}, "")


def _signal_then(reply: object) -> Callable[[], object]:
    def deliver() -> object:
        os.kill(os.getpid(), signal.SIGTERM)
        return reply

    return deliver


@pytest.fixture
def guard() -> Iterator[MagicMock]:
    """Count the stop guards a placement installs while the test runs."""
    with patch.object(
        StopSignals, "guard", autospec=True, side_effect=StopSignals.guard
    ) as mock:
        yield mock


def test_a_signal_while_placing_probes_under_the_same_guard(
    capsys: pytest.CaptureFixture[str], guard: MagicMock
) -> None:
    control = _Control(DetachSignalError(signal.SIGTERM), _status("live"))
    with pytest.raises(typer.Exit) as raised:
        _place(control)
    assert raised.value.exit_code == _TERM
    assert control.sent == ["start_scoped", "status"]
    assert f"call {_ID} is still live" in capsys.readouterr().err
    assert guard.call_count == 1


def test_a_second_signal_while_probing_still_says_where_the_call_stands(
    capsys: pytest.CaptureFixture[str], guard: MagicMock
) -> None:
    """The handlers are never down between the first signal and the probe."""
    control = _Control(DetachSignalError(signal.SIGTERM), _signal_then(_status("live")))
    with pytest.raises(typer.Exit) as raised:
        _place(control)
    assert raised.value.exit_code == _TERM
    assert "the call may still be live" in capsys.readouterr().err
    assert guard.call_count == 1


def test_a_lost_connection_while_following_probes_under_the_same_guard(
    capsys: pytest.CaptureFixture[str], guard: MagicMock
) -> None:
    control = _Control(
        _status("live"), VoxdConnectionError("restarted"), _status("live")
    )
    with pytest.raises(typer.Exit) as raised:
        _place(control)
    assert raised.value.exit_code == 3
    assert control.sent == ["start_scoped", "status", "status"]
    assert "status lost" in capsys.readouterr().err
    assert guard.call_count == 1


def test_a_signal_during_the_probe_after_a_lost_connection_is_not_fatal(
    capsys: pytest.CaptureFixture[str],
) -> None:
    control = _Control(
        _status("live"),
        VoxdConnectionError("restarted"),
        _signal_then(_status("live")),
    )
    with pytest.raises(typer.Exit) as raised:
        _place(control)
    assert raised.value.exit_code == _TERM
    assert "the call may still be live" in capsys.readouterr().err


def test_a_refused_connection_while_placing_is_unavailable_not_probed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    control = _Control(VoxdRefusedError("no voxd"))
    with pytest.raises(typer.Exit) as raised:
        _place(control)
    assert raised.value.exit_code == 1
    assert control.sent == ["start_scoped"]
    assert "Call unavailable: no voxd" in capsys.readouterr().err


def test_a_lost_connection_the_probe_finds_ended_reports_the_end(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _place(_Control(_status("live"), VoxdConnectionError("x"), _status("ended")))
    assert "still live" not in capsys.readouterr().err


def test_a_refused_probe_says_it_cannot_tell(
    capsys: pytest.CaptureFixture[str],
) -> None:
    control = _Control(
        _status("live"), VoxdConnectionError("x"), VoxdRefusedError("closed")
    )
    with pytest.raises(typer.Exit) as raised:
        _place(control)
    assert raised.value.exit_code == 3
    err = capsys.readouterr().err
    assert "cannot tell what became of call" in err
    assert "is gone" not in err


def test_a_probe_that_finds_another_running_call_never_advises_stopping_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    control = _Control(
        _status("live"), VoxdConnectionError("x"), _status("live", "someone-else")
    )
    with pytest.raises(typer.Exit):
        _place(control)
    err = capsys.readouterr().err
    assert f"call {_ID} is not the current call" in err
    assert "vox call stop" not in err


@pytest.mark.parametrize(
    "lost", [VoxdConnectionError("dropped"), VoxdProtocolError("unreadable")]
)
def test_a_lost_start_reply_probes_and_reports_the_live_call(
    capsys: pytest.CaptureFixture[str], lost: Exception
) -> None:
    """voxd may have registered the call before the reply was lost."""
    control = _Control(lost, _status("live"))
    with pytest.raises(typer.Exit) as raised:
        _place(control)
    assert raised.value.exit_code == 3
    assert control.sent == ["start_scoped", "status"]
    err = capsys.readouterr().err
    assert f"call {_ID} is still live" in err
    assert "Call unavailable" not in err


def test_a_lost_start_reply_the_probe_cannot_answer_says_it_cannot_tell(
    capsys: pytest.CaptureFixture[str],
) -> None:
    control = _Control(
        VoxdConnectionError("dropped"), VoxdRefusedError("voxd went away")
    )
    with pytest.raises(typer.Exit):
        _place(control)
    err = capsys.readouterr().err
    assert "cannot tell what became of call" in err
    assert "Call unavailable" not in err


def test_a_status_lost_after_the_end_still_waits_for_the_handoff_to_seal(
    capsys: pytest.CaptureFixture[str],
) -> None:
    control = _Control(
        _status("live"),
        VoxdConnectionError("restarted"),
        _status("ended", handoff="collecting"),
        _status("ended", handoff="complete"),
    )
    _place(control)
    out = capsys.readouterr().out
    assert "unsealed" not in out
    assert control.sent == ["start_scoped", "status", "status", "status"]
