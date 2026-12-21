"""CallProbe says only what one status read proves about a call."""

from __future__ import annotations

import signal
from typing import TYPE_CHECKING, cast

import pytest
import typer

from punt_vox.cli.commands.voice_call_departure import Departure
from punt_vox.cli.commands.voice_call_detach import CallDetach
from punt_vox.cli.commands.voice_call_probe import CallProbe
from punt_vox.cli.commands.voice_call_status import CallStatusView
from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdProtocolError,
    VoxdRefusedError,
)

if TYPE_CHECKING:
    from punt_vox.cli.commands.voice_call_control import CallControl

_MINE = "abc123"


def _status(state: str, call_id: str = _MINE) -> CallStatusView:
    return CallStatusView(
        {"state": state, "call_id": call_id, "transcript": [], "tool_calls": []}
    )


class _Control:
    """A control whose one status read answers with *reply*, raising it if an error."""

    def __init__(self, reply: CallStatusView | Exception) -> None:
        self._reply = reply

    async def request(self, operation: str) -> CallStatusView:
        assert operation == "status"
        if isinstance(self._reply, Exception):
            raise self._reply
        return self._reply


async def _where(
    reply: CallStatusView | Exception, *, placing: bool = False
) -> CallStatusView:
    control = cast("CallControl", _Control(reply))
    detach = CallDetach(_MINE, placing=placing)
    return await CallProbe(control).where(detach, Departure.signalled(signal.SIGTERM))


async def _says(
    capsys: pytest.CaptureFixture[str],
    reply: CallStatusView | Exception,
    *,
    placing: bool = False,
) -> str:
    with pytest.raises(typer.Exit) as exit_:
        await _where(reply, placing=placing)
    assert exit_.value.exit_code == 143
    return capsys.readouterr().err


async def test_an_ended_call_is_returned_for_its_report() -> None:
    ended = _status("ended")
    assert await _where(ended) is ended


async def test_the_status_it_reads_is_kept_on_the_detach() -> None:
    """A signal handled before the probe's result is delivered sees the end."""
    ended = _status("ended")
    detach = CallDetach(_MINE)
    await CallProbe(cast("CallControl", _Control(ended))).where(
        detach, Departure("x", 143)
    )
    assert detach.last_end is ended


async def test_a_running_call_is_said_to_be_live(
    capsys: pytest.CaptureFixture[str],
) -> None:
    err = await _says(capsys, _status("live"))
    assert f"call {_MINE} is still live in voxd" in err


async def test_a_refused_connection_does_not_say_the_call_is_gone(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """voxd stopping closes its port while the call it was ending winds down."""
    err = await _says(capsys, VoxdRefusedError("nothing listens"))
    assert "voxd is unreachable" in err
    assert f"cannot tell what became of call {_MINE}" in err
    assert "`vox call status`" in err
    assert "is gone" not in err


async def test_a_dropped_connection_does_not_mean_the_call_is_gone(
    capsys: pytest.CaptureFixture[str],
) -> None:
    err = await _says(capsys, VoxdConnectionError("handshake rejected"))
    assert "status unavailable; the call may still be live" in err
    assert "`vox call status` to check it, `vox call stop` to end it" in err
    assert "is gone" not in err


async def test_an_unreadable_answer_means_the_call_may_be_live(
    capsys: pytest.CaptureFixture[str],
) -> None:
    err = await _says(capsys, VoxdProtocolError("bad reply"))
    assert "the call may still be live" in err


async def test_an_ended_other_call_means_voxd_does_not_report_this_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    err = await _says(capsys, _status("ended", "someone-else"))
    assert f"voxd does not report call {_MINE} as running" in err


async def test_another_running_call_is_never_advised_to_be_stopped(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`vox call stop` ends whichever call is running: here, someone else's."""
    err = await _says(capsys, _status("live", "someone-else"))
    assert f"call {_MINE} is not the current call" in err
    assert "`vox call status`" in err
    assert "vox call stop" not in err


async def test_another_running_call_while_placing_is_never_advised_to_be_stopped(
    capsys: pytest.CaptureFixture[str],
) -> None:
    err = await _says(capsys, _status("live", "someone-else"), placing=True)
    assert f"call {_MINE} is not the current call" in err
    assert "vox call stop" not in err
    assert "still live" not in err


async def test_an_idle_voxd_while_placing_is_no_answer_about_this_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    err = await _says(capsys, _status("idle", "someone-else"), placing=True)
    assert f"call {_MINE} was being placed when this CLI exited" in err
    assert "does not report" not in err
    assert "still live" not in err
