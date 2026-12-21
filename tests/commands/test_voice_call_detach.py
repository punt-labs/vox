"""Tests for :mod:`punt_vox.cli.commands.voice_call_detach`."""

from __future__ import annotations

import asyncio
import contextlib
import signal
import time

import pytest
import typer

from punt_vox.cli.commands.voice_call_departure import Departure
from punt_vox.cli.commands.voice_call_detach import (
    CallDetach,
    DetachSignalError,
    StopSignals,
)
from punt_vox.cli.commands.voice_call_follow import CallFollower
from punt_vox.cli.commands.voice_call_status import CallStatusView


async def _signalled_while_busy(number: signal.Signals) -> None:
    """Deliver *number* while a sibling task swallows every exception it meets."""

    async def swallower() -> None:
        while True:
            with contextlib.suppress(Exception):
                time.sleep(0.001)  # Keep the loop busy between its turns.
                await asyncio.sleep(0)

    sibling = asyncio.ensure_future(swallower())
    asyncio.get_running_loop().call_later(0.05, signal.raise_signal, number)
    try:
        await asyncio.sleep(30)
    finally:
        sibling.cancel()


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP])
def test_a_stop_signal_ends_the_work_whatever_other_tasks_do(
    number: signal.Signals,
) -> None:
    with pytest.raises(DetachSignalError) as raised:
        CallFollower.run(StopSignals().guard(_signalled_while_busy(number)))
    assert raised.value.arrived == number


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP])
def test_the_signal_handlers_are_put_back(number: signal.Signals) -> None:
    before = signal.getsignal(number)

    async def work() -> int:
        return 7

    assert CallFollower.run(StopSignals().guard(work())) == 7
    assert signal.getsignal(number) == before


def test_work_that_raises_is_not_mistaken_for_a_signal() -> None:
    async def work() -> None:
        raise LookupError("not a signal")

    with pytest.raises(LookupError):
        CallFollower.run(StopSignals().guard(work()))


def test_leaving_prints_one_line_naming_the_call_and_both_verbs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = CallDetach("abc123").leave(Departure("a cause", 7))
    err = capsys.readouterr().err
    assert isinstance(code, typer.Exit)
    assert code.exit_code == 7
    (line,) = err.splitlines()
    assert "a cause" in line
    assert "abc123 is still live in voxd" in line
    assert "`vox call status` to check it" in line
    assert "rejoin" not in line
    assert "`vox call stop` to end it" in line


def test_an_unsure_exit_says_the_call_may_be_live(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = CallDetach("abc123").unsure(Departure.status_lost("status lost"))
    (line,) = capsys.readouterr().err.splitlines()
    assert code.exit_code == 3
    assert "status lost; the call may still be live" in line
    assert "abc123" in line


def test_an_unreachable_voxd_says_the_call_cannot_be_told(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = CallDetach("abc123").unreachable(Departure.status_lost("status lost"))
    (line,) = capsys.readouterr().err.splitlines()
    assert code.exit_code == 3
    assert "voxd is unreachable" in line
    assert "cannot tell what became of call abc123" in line
    assert "is gone" not in line
    assert "still live" not in line


def test_leaving_without_a_live_status_says_the_status_is_unknown(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = CallDetach("abc123").interrupted()
    (line,) = capsys.readouterr().err.splitlines()
    assert code.exit_code == 130
    assert "status unknown" in line
    assert "still live" not in line


def test_leaving_after_a_live_status_says_the_call_is_live(
    capsys: pytest.CaptureFixture[str],
) -> None:
    detach = CallDetach("abc123")
    detach.saw(CallStatusView({"state": "live", "call_id": "abc123", "tool_calls": []}))
    detach.signalled(DetachSignalError(signal.SIGTERM))
    assert "abc123 is still live in voxd" in capsys.readouterr().err


def test_a_signal_exits_with_the_shells_status_for_it() -> None:
    exit_ = CallDetach("abc").signalled(DetachSignalError(signal.SIGHUP))
    assert exit_.exit_code == 128 + signal.SIGHUP


def test_ctrl_c_exits_130() -> None:
    assert CallDetach("abc").interrupted().exit_code == 130
