"""Tests for :mod:`punt_vox.commands.voice_call_detach`."""

from __future__ import annotations

import signal

import pytest
import typer

from punt_vox.commands.voice_call_detach import (
    CallDetach,
    DetachSignalError,
    StopSignals,
)


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP])
def test_a_stop_signal_raises_while_the_view_is_active(number: signal.Signals) -> None:
    with StopSignals(), pytest.raises(DetachSignalError) as raised:
        signal.raise_signal(number)
    assert raised.value.arrived == number


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP])
def test_the_signal_handlers_are_put_back(number: signal.Signals) -> None:
    before = signal.getsignal(number)
    with StopSignals():
        assert signal.getsignal(number) != before
    assert signal.getsignal(number) == before


def test_leaving_prints_one_line_naming_the_call_and_both_verbs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = CallDetach("abc123").leave("a cause", 7)
    err = capsys.readouterr().err
    assert isinstance(code, typer.Exit)
    assert code.exit_code == 7
    (line,) = err.splitlines()
    assert "a cause" in line
    assert "abc123 is still live in voxd" in line
    assert "`vox call status` to rejoin" in line
    assert "`vox call stop` to end it" in line


def test_a_signal_exits_with_the_shells_status_for_it() -> None:
    exit_ = CallDetach("abc").signalled(DetachSignalError(signal.SIGHUP))
    assert exit_.exit_code == 128 + signal.SIGHUP


def test_ctrl_c_exits_130() -> None:
    assert CallDetach("abc").interrupted().exit_code == 130
