"""Tests for what a ``music create`` reports: the tracks started, or why none."""

from __future__ import annotations

from punt_vox.core.types.programs.track_origin import (
    NO_ORIGIN,
    NO_SOURCE,
    BasedOn,
    TrackOrigin,
)
from punt_vox.daemon.programs.album_manifest import AlbumManifest
from punt_vox.daemon.programs.album_tags import AlbumTags
from punt_vox.daemon.programs.creation import AlbumTally, CreationStart
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry

from .conftest import make_manifest


def _nothing_to_make(
    manifest: AlbumManifest, *, held: bool, lost: int = 0
) -> CreationStart:
    """Return the empty start an album's manifest yields."""
    ready = len(manifest.ready_parts())
    tally = AlbumTally(ready, len(manifest.parts) - ready, lost, held)
    return CreationStart.nothing_to_make(manifest.tags, tally, album_id="a3f1c9")


def test_a_start_reports_its_indices() -> None:
    tags = AlbumTags(style="techno", vibe="calm", name="mix")
    outcome = CreationStart.started(
        tags, (1, 2), album_id="a3f1c9", origin=NO_ORIGIN
    ).outcome()
    assert (outcome.applied, outcome.started) == (True, (1, 2))


def test_a_full_album_names_its_finished_and_failed_tracks() -> None:
    manifest = make_manifest(1, 2, name="mix").with_part(
        PartEntry(3, "003.mp3", PartStatus.FAILED, reason="bad_prompt")
    )
    outcome = _nothing_to_make(manifest, held=False).outcome()
    assert outcome.message == (
        "no tracks to make: mix has 2 finished and 1 failed tracks;"
        " a failed track is not made again"
    )


def test_unrecorded_tracks_are_named_as_a_reason() -> None:
    manifest = make_manifest(*range(1, 12), name="mix")
    outcome = _nothing_to_make(manifest, held=False, lost=1).outcome()
    assert outcome.message == (
        "no tracks to make: mix has 11 finished and 0 failed tracks, and 1 whose"
        " outcome was not recorded (see music list); a failed track is not made"
        " again"
    )


def test_a_held_album_says_it_is_already_being_made() -> None:
    manifest = make_manifest(name="mix")
    outcome = _nothing_to_make(manifest, held=True).outcome()
    assert outcome.message == "no tracks to make: the rest of mix is already being made"


def test_an_empty_start_is_refused_with_no_indices() -> None:
    outcome = _nothing_to_make(make_manifest(), held=False).outcome()
    assert (outcome.applied, outcome.started) == (False, ())


def test_a_start_names_the_album_it_made_for_play() -> None:
    tags = AlbumTags(style="techno", vibe="calm", name="mix-2")
    outcome = CreationStart.started(
        tags, (1,), album_id="a3f1c9", origin=NO_ORIGIN
    ).outcome()
    assert (outcome.album, outcome.album_id) == ("mix-2", "a3f1c9")


def test_a_refused_start_still_names_the_album() -> None:
    start = _nothing_to_make(make_manifest(1, name="mix"), held=True)
    assert start.outcome().album_id == "a3f1c9"


def test_the_outcome_wire_form_carries_the_album() -> None:
    tags = AlbumTags(style="techno", vibe="calm", name="mix")
    wire = (
        CreationStart.started(tags, (1,), album_id="a3f1c9", origin=NO_ORIGIN)
        .outcome()
        .to_dict()
    )
    assert (wire["album"], wire["album_id"]) == ("mix", "a3f1c9")


def test_a_start_reports_the_request_and_the_source_it_records() -> None:
    source = BasedOn("7f3a91", "Dawn Patrol")
    origin = TrackOrigin(user_request="slower", based_on=source)
    tags = AlbumTags(style="techno", vibe="calm")
    start = CreationStart.started(tags, (1,), album_id="a3f1c9", origin=origin)
    outcome = start.outcome()
    assert (outcome.user_request, outcome.based_on) == ("slower", source)


def test_an_empty_start_reports_no_record() -> None:
    outcome = _nothing_to_make(make_manifest(), held=False).outcome()
    assert (outcome.user_request, outcome.based_on) == ("", NO_SOURCE)
