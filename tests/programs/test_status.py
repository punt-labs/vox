"""Tests for the format-spanning ``ProgramStatus`` playback surface."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest

from punt_vox.core.types.programs import Mode, ProgramName, ProgramStatus
from punt_vox.core.types.programs.playback_fault import PlaybackFault, PlaybackFaultKind
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.core.types.programs.wire import JsonObject


def _playing(name: str = "ambient_techno", of: int = 12) -> ProgramStatus:
    return ProgramStatus.radio(ProgramName(name), NowPlaying(index=1, of=of))


def test_idle_has_no_name() -> None:
    status = ProgramStatus.idle()
    assert (status.name, status.mode, status.now_playing) == (None, Mode.OFF, None)


def test_is_playing_is_the_audible_gate() -> None:
    assert (ProgramStatus.idle().is_playing, _playing().is_playing) == (False, True)


def test_a_selection_with_no_track_playing_is_not_playing() -> None:
    # An emptied selection keeps its name and mode, but no track plays.
    assert ProgramStatus.radio(ProgramName("radio"), None).is_playing is False


def test_status_carries_nothing_of_creation() -> None:
    record = _playing().to_dict()
    assert {"generation", "failed_parts"}.isdisjoint(record)


@pytest.mark.parametrize("build", [ProgramStatus.idle, _playing])
def test_wire_round_trips(build: Callable[[], ProgramStatus]) -> None:
    original = build()
    restored = ProgramStatus.from_wire(JsonObject.coerce(original.to_dict(), "status"))
    assert restored == original


def test_playback_error_surfaces_and_round_trips() -> None:
    """A player spawn fault reaches a client via status, not a log."""
    fault = PlaybackFault(
        part_index=2,
        reason="afplay: No such file or directory",
        kind=PlaybackFaultKind.PLAYER_UNAVAILABLE,
    )
    original = ProgramStatus.radio(ProgramName("x"), NowPlaying(1, 2), fault)

    restored = ProgramStatus.from_wire(JsonObject.coerce(original.to_dict(), "status"))

    assert restored.playback_error == fault


def test_healthy_player_has_no_playback_error() -> None:
    assert _playing().to_dict()["playback_error"] is None


def test_now_playing_renders_its_own_transport_phrase() -> None:
    assert NowPlaying(index=2, of=5).position(paused=False) == "playing 2 of 5"
    assert NowPlaying(index=2, of=5).position(paused=True) == "paused 2 of 5"


def test_summary_of_an_idle_daemon_says_nothing_is_playing() -> None:
    assert ProgramStatus.idle().summary() == "Nothing playing."


def test_summary_names_the_program_and_its_position() -> None:
    summary = _playing(of=1).summary()
    assert summary == "ambient_techno [music] — playing 1 of 1"


def test_summary_says_paused_for_a_suspended_source() -> None:
    """A held source must not read as "playing" -- it has stopped advancing."""
    summary = replace(_playing(), paused=True).summary()
    assert "paused 1 of 12" in summary


def test_summary_of_a_named_source_with_no_cursor_reports_stopped() -> None:
    summary = ProgramStatus.radio(ProgramName("saved"), None).summary()
    assert summary.endswith("stopped")
