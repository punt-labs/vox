"""Tests for the roles the status projection reads.

``SelectionStatus`` is how the projection tells a playing selection from the
idle source without naming either class, so these tests pin which sources
claim it. ``FaultSource`` is filled by the mpv supervisor and
``TrackFaultSource`` by the track-health record; each is checked through the role.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.core.types.programs.playback_fault import PlaybackFaultKind
from punt_vox.daemon.programs.idle_playback import IdlePlayback
from punt_vox.daemon.programs.mpv.mpv_supervisor import MpvSupervisor
from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.playback_health import PlaybackHealth
from punt_vox.daemon.programs.rotate_policy import RotatePolicy
from punt_vox.daemon.programs.selection import Selection
from punt_vox.daemon.programs.selection_playback import SelectionPlayback
from punt_vox.daemon.programs.status_sources import (
    FaultSource,
    SelectionStatus,
    TrackFaultSource,
)

from .conftest import FakeSleeper

if TYPE_CHECKING:
    from pathlib import Path


def _playing() -> SelectionPlayback:
    selection = Selection.from_albums([("album-a", (Part("001.mp3", 1),))])
    return SelectionPlayback(selection, RotatePolicy())


def test_a_selection_cursor_is_a_selection_status() -> None:
    assert isinstance(_playing(), SelectionStatus)


def test_the_idle_source_is_not_a_selection_status() -> None:
    assert not isinstance(IdlePlayback(), SelectionStatus)


def test_a_fresh_supervisor_holds_no_fault(tmp_path: Path) -> None:
    process: FaultSource = MpvSupervisor(tmp_path / "mpv.sock", FakeSleeper())
    assert process.fault is None


def test_track_health_reports_its_recorded_fault() -> None:
    health = PlaybackHealth()
    health.record(Part("001.mp3", 1), "unplayable", PlaybackFaultKind.TRACK_ERROR)
    track: TrackFaultSource = health
    fault = track.fault_for(Part("001.mp3", 1))
    assert fault is not None
    assert fault.kind is PlaybackFaultKind.TRACK_ERROR
