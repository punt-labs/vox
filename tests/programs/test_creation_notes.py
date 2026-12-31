"""Tests for the creation lines ``music status`` shows per album."""

from __future__ import annotations

from punt_vox.daemon.programs.creation_notes import CreationNotes
from punt_vox.daemon.programs.types import AlbumListRow


def _row(
    *,
    making: bool = False,
    error: str | None = None,
    failed: int = 0,
    last_failure: str | None = None,
    unrecorded: list[str] | None = None,
    unmade: int = 0,
    last_unmade: str | None = None,
) -> AlbumListRow:
    return {
        "id": "a3f1c9",
        "style": "techno",
        "vibe": "calm",
        "name": "mix",
        "format": "music",
        "ready": 3,
        "total": 3,
        "failed": failed,
        "last_failure": last_failure,
        "unrecorded": unrecorded or [],
        "error": error,
        "making": making,
        "unmade": unmade,
        "last_unmade": last_unmade,
        "created": "2026-01-01T00:00:00Z",
    }


def test_a_quiet_album_has_no_notes() -> None:
    assert CreationNotes.of([_row()]) == ()


def test_an_album_being_made_is_named() -> None:
    assert CreationNotes.of([_row(making=True)]) == ("making: mix",)


def test_an_unreadable_album_says_why() -> None:
    assert CreationNotes.of([_row(error="bad json")]) == ("mix: unreadable: bad json",)


def test_failed_tracks_carry_the_last_reason() -> None:
    notes = CreationNotes.of([_row(failed=2, last_failure="bad_prompt")])
    assert notes == ("mix: 2 track(s) failed (last: bad_prompt)",)


def test_unrecorded_tracks_are_listed_under_the_album() -> None:
    notes = CreationNotes.of([_row(unrecorded=["track 4 was made"])])
    assert notes == ("mix: track 4 was made",)


def test_unmade_tracks_say_how_to_retry() -> None:
    notes = CreationNotes.of([_row(unmade=2, last_unmade="429 Too Many Requests")])
    assert notes == (
        "mix: 2 track(s) not made (429 Too Many Requests); run music create to retry",
    )


def test_unmade_tracks_without_a_reason_still_say_how_to_retry() -> None:
    assert CreationNotes.of([_row(unmade=1)]) == (
        "mix: 1 track(s) not made; run music create to retry",
    )
