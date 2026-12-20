"""Tests for one Part's manifest record: its two outcomes and its wire form."""

from __future__ import annotations

import pytest

from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.daemon.programs.part import Part, PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry

_READY = PartEntry(1, "001.mp3", PartStatus.READY, duration_ms=120_000, prompt="p")
_FAILED = PartEntry(2, "002.mp3", PartStatus.FAILED, reason="bad_prompt", prompt="q")


def _round_trip(entry: PartEntry) -> PartEntry:
    return PartEntry.from_wire(JsonObject(entry.to_dict(), "part"))


def test_a_ready_entry_is_ready() -> None:
    assert _READY.is_ready is True


def test_a_failed_entry_is_not_ready() -> None:
    assert _FAILED.is_ready is False


def test_as_part_keeps_the_file_and_the_intrinsic_index() -> None:
    assert _FAILED.as_part() == Part("002.mp3", 2)


@pytest.mark.parametrize("entry", [_READY, _FAILED], ids=["ready", "failed"])
def test_wire_round_trips(entry: PartEntry) -> None:
    assert _round_trip(entry) == entry


def test_wire_form_omits_each_absent_optional() -> None:
    assert _READY.to_dict() == {
        "index": 1,
        "file": "001.mp3",
        "status": "ready",
        "duration_ms": 120_000,
        "prompt": "p",
    }


def test_a_failed_entry_carries_its_reason_on_the_wire() -> None:
    assert _FAILED.to_dict()["reason"] == "bad_prompt"


def test_an_entry_without_a_prompt_reads_back_without_one() -> None:
    bare = PartEntry(3, "003.mp3", PartStatus.READY, duration_ms=1)
    assert _round_trip(bare).prompt is None


def test_an_unknown_status_is_refused() -> None:
    record: dict[str, object] = {"index": 1, "file": "001.mp3", "status": "unheard"}
    with pytest.raises(ValueError, match="unheard"):
        PartEntry.from_wire(JsonObject(record, "part"))


def test_a_missing_file_is_refused() -> None:
    with pytest.raises(ValueError, match="file"):
        PartEntry.from_wire(JsonObject({"index": 1, "status": "ready"}, "part"))
