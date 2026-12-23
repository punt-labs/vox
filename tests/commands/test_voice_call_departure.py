"""Tests for Departure, the cause and exit status of a ``vox call`` that leaves."""

from __future__ import annotations

import signal

from punt_vox.cli.commands.voice_call_departure import Departure


def test_a_ctrl_c_exits_with_the_shell_interrupt_status() -> None:
    assert Departure.interrupted() == Departure("interrupted", 130)


def test_a_signal_names_itself_and_exits_128_plus_its_number() -> None:
    assert Departure.signalled(signal.SIGTERM) == Departure("SIGTERM", 143)
    assert Departure.signalled(signal.SIGHUP) == Departure("SIGHUP", 129)


def test_a_lost_status_keeps_its_cause_and_exits_3() -> None:
    departure = Departure.status_lost("start reply lost")

    assert departure.cause == "start reply lost"
    assert departure.code == 3
