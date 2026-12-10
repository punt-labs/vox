"""Tests for what a ``music on`` reports: the tracks started, or why none."""

from __future__ import annotations

from punt_vox.voxd.programs.album_tags import AlbumTags
from punt_vox.voxd.programs.creation import CreationStart
from punt_vox.voxd.programs.manifest import AlbumManifest
from punt_vox.voxd.programs.part import PartStatus
from punt_vox.voxd.programs.part_entry import PartEntry

from .conftest import make_manifest


def _nothing_to_make(
    manifest: AlbumManifest, *, held: bool, lost: int = 0
) -> CreationStart:
    """Return the empty start an album's manifest yields."""
    ready = len(manifest.ready_parts())
    return CreationStart.nothing_to_make(
        manifest.tags,
        ready=ready,
        failed=len(manifest.parts) - ready,
        held=held,
        lost=lost,
    )


def test_a_start_reports_its_indices() -> None:
    tags = AlbumTags(style="techno", vibe="calm", name="mix")
    outcome = CreationStart.started(tags, (1, 2)).outcome()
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
