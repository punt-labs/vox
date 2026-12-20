"""Tests for projecting step admission from pending source changes."""

from __future__ import annotations

from unittest.mock import create_autospec

from punt_vox.daemon.programs.lifecycle_signal import TurnOff
from punt_vox.daemon.programs.playback_signal import StepForward
from punt_vox.daemon.programs.select_signal import SwitchSelection
from punt_vox.daemon.programs.source_projection import SourceProjection
from punt_vox.daemon.programs.step_admission import StepAdmission


def test_last_source_change_decides_until_consumed() -> None:
    admission = StepAdmission()
    on = SourceProjection(is_active=True, locators=frozenset())
    start = create_autospec(SwitchSelection, instance=True, projection=on)
    restart = create_autospec(SwitchSelection, instance=True, projection=on)
    stop = create_autospec(TurnOff, instance=True, projection=SourceProjection.idle())
    step = StepForward()

    assert admission.admit(start, active=False)
    assert admission.admit(stop, active=False)
    assert not admission.admit(step, active=False)
    admission.consume(start)
    assert not admission.admit(step, active=True)
    assert admission.admit(restart, active=True)
    admission.consume(stop)
    assert admission.admit(step, active=False)
    admission.consume(restart)
    assert not admission.admit(step, active=False)
    assert admission.admit(step, active=True)


def test_pending_locators_span_every_queued_switch_until_consumed() -> None:
    admission = StepAdmission()
    first = create_autospec(
        SwitchSelection,
        instance=True,
        projection=SourceProjection(is_active=True, locators=frozenset({"a"})),
    )
    second = create_autospec(
        SwitchSelection,
        instance=True,
        projection=SourceProjection(is_active=True, locators=frozenset({"b"})),
    )
    admission.admit(first, active=False)
    admission.admit(second, active=False)
    assert admission.pending_locators == frozenset({"a", "b"})
    admission.consume(first)
    assert admission.pending_locators == frozenset({"b"})
    admission.consume(second)
    assert admission.pending_locators == frozenset()
