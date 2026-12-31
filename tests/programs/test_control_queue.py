"""Tests for FIFO admission while playback is off."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import create_autospec

from punt_vox.daemon.programs.control_queue import ControlQueue
from punt_vox.daemon.programs.idle_playback import IdlePlayback
from punt_vox.daemon.programs.lifecycle_signal import TurnOff
from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.playback_signal import Rotate, StepBack, StepForward
from punt_vox.daemon.programs.playback_source import Cue
from punt_vox.daemon.programs.select_signal import SwitchSelection
from punt_vox.daemon.programs.step_admission import StepAdmission
from punt_vox.daemon.programs.suspension import PlaybackSuspension

from ._mpv_fakes import FakePlayer

if TYPE_CHECKING:
    from punt_vox.daemon.programs.selection_playback import SelectionPlayback


async def test_only_pending_starts_admit_steps_while_off(
    rotating: SelectionPlayback,
) -> None:
    idle = IdlePlayback()
    queue = ControlQueue(StepAdmission())
    suspension = PlaybackSuspension(FakePlayer())
    off = create_autospec(TurnOff, instance=True)
    rotate = Rotate(Cue(Part("001.mp3", 1)), suspension, off)
    first = create_autospec(SwitchSelection, instance=True, leaves=rotating)
    second = create_autospec(SwitchSelection, instance=True, leaves=rotating)
    step = StepForward()
    assert queue.post(idle, rotate)
    assert not queue.post(idle, step)
    assert queue.post(idle, first)
    assert queue.post(idle, second)
    assert await queue.get() is rotate
    queue.task_done()
    assert await queue.get() is first
    queue.task_done()
    assert queue.post(idle, step)
    assert await queue.get() is second
    queue.task_done()
    assert not queue.post(idle, StepBack())
    assert await queue.get() is step
    queue.task_done()
    await queue.join()
