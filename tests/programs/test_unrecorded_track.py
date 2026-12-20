"""Tests for the track a creation made or failed but could not write down."""

from __future__ import annotations

from punt_vox.daemon.programs.creation.unrecorded_track import (
    UnrecordedTrack,
    UnrecordedTrackError,
)
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry


def test_a_made_track_says_it_was_made_but_not_recorded() -> None:
    entry = PartEntry(3, "003.mp3", PartStatus.READY)
    track = UnrecordedTrack.of(entry, "[Errno 28] No space left on device")
    assert track.describe() == (
        "track 3 was made but not recorded: [Errno 28] No space left on device"
    )


def test_a_failed_track_keeps_its_failure_reason() -> None:
    entry = PartEntry(4, "004.mp3", PartStatus.FAILED, reason="bad_prompt")
    track = UnrecordedTrack.of(entry, "disk full")
    assert track.describe() == (
        "track 4 failed (bad_prompt) and the failure was not recorded: disk full"
    )


def test_the_error_carries_its_track_and_prints_the_same_line() -> None:
    track = UnrecordedTrack.of(PartEntry(1, "001.mp3", PartStatus.READY), "x")
    error = UnrecordedTrackError.of(track)
    assert (error.track, str(error)) == (track, track.describe())


def test_the_error_repr_names_the_track_and_its_message() -> None:
    track = UnrecordedTrack.of(PartEntry(2, "002.mp3", PartStatus.READY), "full")
    assert repr(UnrecordedTrackError.of(track)) == (
        "UnrecordedTrackError(track=2, "
        "message='track 2 was made but not recorded: full')"
    )
