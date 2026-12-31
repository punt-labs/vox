"""Tests for one album's creation ledger and its unrecorded tracks."""

from __future__ import annotations

from punt_vox.daemon.programs.creation.album_ledger import AlbumLedger
from punt_vox.daemon.programs.creation.unrecorded_track import (
    UnrecordedTrack,
    UnrecordedTrackError,
)
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.part_tags import PartTags
from punt_vox.daemon.programs.producer import PartSpec


def _lost(index: int) -> UnrecordedTrack:
    entry = PartEntry(index, f"{index:03d}.mp3", PartStatus.READY)
    return UnrecordedTrack.of(entry, "[Errno 28] No space left on device")


def _spec(index: int, prompt: str = "reel") -> PartSpec:
    return PartSpec(prompt, index, PartTags("Reel", "Mix", "folk", index, 12))


def test_a_new_ledger_is_idle() -> None:
    assert AlbumLedger().is_busy is False


def test_held_and_unrecorded_tracks_are_both_taken() -> None:
    ledger = AlbumLedger()
    ledger.hold((_spec(1), _spec(2)))
    ledger.lose(_lost(5))
    assert ledger.taken() == frozenset({1, 2, 5})


def test_releasing_every_held_track_ends_the_busy_state() -> None:
    ledger = AlbumLedger()
    ledger.hold((_spec(1),))
    ledger.release(1)
    assert ledger.is_busy is False


def test_a_track_made_under_another_number_is_no_longer_unmade() -> None:
    ledger = AlbumLedger()
    ledger.hold((_spec(1, "reel"), _spec(2, "jig")))
    ledger.abandon((1, 2), "503")
    ledger.hold((_spec(5, "reel"),))
    assert ledger.unmade() == {2: "503"}


def test_unrecorded_tracks_come_back_in_index_order() -> None:
    ledger = AlbumLedger()
    ledger.lose(_lost(9))
    ledger.lose(_lost(2))
    assert [track.index for track in ledger.unrecorded()] == [2, 9]


def test_the_error_describes_its_track() -> None:
    assert str(UnrecordedTrackError.of(_lost(3))) == (
        "track 3 was made but not recorded: [Errno 28] No space left on device"
    )
