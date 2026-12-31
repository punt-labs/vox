"""Creation notes on a program status: the wire shape and the summary text."""

from __future__ import annotations

from dataclasses import replace

from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.wire import JsonObject


def test_notes_round_trip_the_wire() -> None:
    status = replace(ProgramStatus.idle(), creation=("making: mix",))
    wire = JsonObject.coerce(status.to_dict(), "status")
    assert ProgramStatus.from_wire(wire).creation == ("making: mix",)


def test_summary_lists_each_note_under_the_settings() -> None:
    status = replace(ProgramStatus.idle(), creation=("making: mix", "mix: 2 failed"))
    assert status.summary().splitlines() == [
        "Nothing playing.",
        "  Shuffle: Off · Repeat: Off · Speed: 1.0x",
        "  making: mix",
        "  mix: 2 failed",
    ]


def test_a_status_without_notes_ends_with_the_settings() -> None:
    assert ProgramStatus.idle().summary().splitlines() == [
        "Nothing playing.",
        "  Shuffle: Off · Repeat: Off · Speed: 1.0x",
    ]
