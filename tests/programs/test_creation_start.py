"""Tests for what a ``music on`` reports: the tracks started, or why none."""

from __future__ import annotations

from punt_vox.voxd.programs.creation import CreationStart
from punt_vox.voxd.programs.part import PartStatus
from punt_vox.voxd.programs.part_entry import PartEntry

from .conftest import make_manifest


def test_a_start_reports_its_indices() -> None:
    outcome = CreationStart.of(make_manifest(), (1, 2), held=True).outcome()
    assert (outcome.applied, outcome.started) == (True, (1, 2))


def test_a_full_album_names_its_finished_and_failed_tracks() -> None:
    manifest = make_manifest(1, 2, name="mix").with_part(
        PartEntry(3, "003.mp3", PartStatus.FAILED, reason="bad_prompt")
    )
    outcome = CreationStart.of(manifest, (), held=False).outcome()
    assert outcome.message == (
        "no tracks to make: mix has 2 finished and 1 failed tracks;"
        " a failed track is not made again"
    )


def test_a_held_album_says_it_is_already_being_made() -> None:
    outcome = CreationStart.of(make_manifest(name="mix"), (), held=True).outcome()
    assert outcome.message == "no tracks to make: the rest of mix is already being made"


def test_an_empty_start_is_refused_with_no_indices() -> None:
    outcome = CreationStart.of(make_manifest(), (), held=False).outcome()
    assert (outcome.applied, outcome.started) == (False, ())
