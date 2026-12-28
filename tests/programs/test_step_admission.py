"""Tests for admitting steps against the source queued starts and stops leave."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import create_autospec

from punt_vox.daemon.programs.idle_playback import IdlePlayback
from punt_vox.daemon.programs.lifecycle_signal import TurnOff
from punt_vox.daemon.programs.playback_signal import StepForward
from punt_vox.daemon.programs.select_signal import SwitchSelection
from punt_vox.daemon.programs.step_admission import StepAdmission

if TYPE_CHECKING:
    from punt_vox.daemon.programs.selection_playback import SelectionPlayback


def test_last_source_change_decides_until_consumed(rotating: SelectionPlayback) -> None:
    admission = StepAdmission()
    idle = IdlePlayback()
    start = create_autospec(SwitchSelection, instance=True, leaves=rotating)
    restart = create_autospec(SwitchSelection, instance=True, leaves=rotating)
    stop = create_autospec(TurnOff, instance=True, leaves=idle)
    step = StepForward()

    assert admission.admit(start, idle)
    assert admission.upcoming(idle) is rotating
    assert admission.admit(stop, idle)
    assert not admission.admit(step, idle)
    admission.consume(start)
    assert not admission.admit(step, rotating)
    assert admission.admit(restart, rotating)
    admission.consume(stop)
    assert admission.admit(step, idle)
    admission.consume(restart)
    assert not admission.admit(step, idle)
    assert admission.admit(step, rotating)
    assert admission.upcoming(rotating) is rotating
