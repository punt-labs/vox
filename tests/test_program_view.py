"""Tests for ``ProgramView`` -- the parts of one program, and its faults."""

from __future__ import annotations

from dataclasses import replace

import pytest
from _program_fakes import PROGRAM_VIEW

from punt_vox.core.types.programs.program_view import (
    FaultState,
    PartFault,
    PartView,
    ProgramView,
)
from punt_vox.core.types.programs.wire import JsonObject


def test_a_view_survives_the_wire() -> None:
    wire = JsonObject(PROGRAM_VIEW.to_wire(), "program_show")
    assert ProgramView.from_wire(wire) == PROGRAM_VIEW


def test_the_text_gives_each_part_the_number_that_play_takes() -> None:
    assert PROGRAM_VIEW.display().splitlines() == [
        PROGRAM_VIEW.summary.display_line(),
        "  part 1: Opening (3:12)",
        "  part 2: Track 3",
        "  track 2 failed: bad_prompt",
        "  track 4 not made: no connection",
    ]


def test_a_track_whose_outcome_was_not_recorded_has_its_line() -> None:
    summary = replace(PROGRAM_VIEW.summary, unrecorded=("track 5 was made, not saved",))
    view = ProgramView(summary, (), ())
    assert view.display().splitlines()[1:] == ["  track 5 was made, not saved"]


def test_a_fault_without_a_reason_says_only_what_happened() -> None:
    assert PartFault(4, FaultState.UNMADE, "").display_line() == "track 4 not made"


@pytest.mark.parametrize(
    ("duration_ms", "shown"), [(59_600, "1:00"), (3_661_000, "61:01"), (400, "0:00")]
)
def test_a_length_is_shown_in_minutes_and_seconds(duration_ms: int, shown: str) -> None:
    assert PartView(1, 1, "A", duration_ms).display_line() == f"part 1: A ({shown})"


def test_an_unknown_fault_state_is_refused() -> None:
    fault = JsonObject({"track": 1, "state": "lost", "reason": "x"}, "fault")
    with pytest.raises(ValueError, match="lost"):
        PartFault.from_wire(fault)
