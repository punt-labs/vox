"""Tests for what one creation makes: the missing tracks and each one's spec."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from _audio_files import write_audio

from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.daemon.programs.album_tags import (
    UNPROMPTED,
    AlbumTags,
    PromptFingerprint,
)
from punt_vox.daemon.programs.creation import AlbumRequest
from punt_vox.daemon.programs.creation.album_ledger import AlbumLedger
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.mp3_file import write_tags
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.part_tags import PartTags
from punt_vox.daemon.programs.producer import PartSpec

from .conftest import seed_album
from .creation_fakes import twelve_prompts

if TYPE_CHECKING:
    from pathlib import Path


_OF_ANOTHER_SCRIPT = PromptFingerprint("9f2a7c31")
_REAL = PromptSet.from_agent(
    "polished production",
    [
        "outrun driver at 118 BPM in A minor, punchy gated snare",
        "dreamwave at 100 BPM in C major, lush pad chords",
        "darksynth at 128 BPM in E minor, distorted bass growl",
        "chillsynth at 90 BPM in D major, mellow pads",
        *["reel at 116 BPM in D major, fiddle lead"] * 8,
    ],
)


def _request(
    root: Path,
    *ready: int,
    prompts: PromptSet | None = None,
    name: str | None = None,
    fingerprint: PromptFingerprint = _OF_ANOTHER_SCRIPT,
) -> AlbumRequest:
    locator = seed_album(root, *ready, name=name, fingerprint=fingerprint)
    return AlbumRequest(
        store=FilesystemProgramStore(root).open(locator),
        tags=AlbumTags(style="techno", vibe="ambient"),
        prompts=prompts or twelve_prompts(),
    )


def _lacking(
    request: AlbumRequest, *held: PartSpec, adds: bool = False
) -> AlbumRequest:
    """Return what the album lacks while a creation makes the ``held`` tracks."""
    ledger = AlbumLedger()
    ledger.hold(held)
    return request.lacking(ledger, adds=adds)


class TestMissing:
    def test_an_empty_album_misses_every_track(self, tmp_path: Path) -> None:
        assert _request(tmp_path).missing(set()) == tuple(range(1, 13))

    def test_a_finished_track_is_not_made_again(self, tmp_path: Path) -> None:
        assert _request(tmp_path, 1, 2).missing(set()) == tuple(range(3, 13))

    def test_a_failed_track_is_not_made_again(self, tmp_path: Path) -> None:
        request = _request(tmp_path)
        request.store.record(
            PartEntry(5, "005.mp3", PartStatus.FAILED, reason="bad_prompt")
        )
        assert 5 not in request.missing(set())

    def test_a_held_track_is_left_to_its_creation(self, tmp_path: Path) -> None:
        assert _request(tmp_path).missing({1, 2, 3}) == tuple(range(4, 13))

    def test_a_full_album_misses_nothing(self, tmp_path: Path) -> None:
        assert _request(tmp_path, *range(1, 13)).missing(set()) == ()

    def test_a_script_of_one_prompt_misses_one_track(self, tmp_path: Path) -> None:
        prompts = PromptSet(base="warm pads", variations=())
        assert _request(tmp_path, prompts=prompts).missing(set()) == (1,)


class TestUnrecordedAudio:
    def test_a_file_with_the_tags_of_the_track_is_recovered(
        self, tmp_path: Path
    ) -> None:
        request = _request(tmp_path)
        target = write_audio(request.store.write_target(3), ms=2_000)
        write_tags(request.specs_for((3,))[0].tags, target)
        (entry,) = _lacking(request).unrecorded_audio()
        assert (entry.index, entry.prompt) == (3, twelve_prompts().prompt_for(2))
        assert entry.duration_ms == pytest.approx(2_000, abs=60)

    def test_a_file_of_the_users_is_not_recovered(self, tmp_path: Path) -> None:
        request = _request(tmp_path)
        write_audio(request.store.write_target(3), title="Mine")
        assert _lacking(request).unrecorded_audio() == ()

    def test_a_symlink_is_not_recovered(self, tmp_path: Path) -> None:
        request = _request(tmp_path)
        real = write_audio(tmp_path / "elsewhere.mp3")
        write_tags(request.specs_for((3,))[0].tags, real)
        request.store.write_target(3).symlink_to(real)
        assert _lacking(request).unrecorded_audio() == ()


class TestAdded:
    """Which tracks of a script a saved album lacks, and the number each gets."""

    def test_a_prompt_that_failed_is_not_made_again(self, tmp_path: Path) -> None:
        request = _request(tmp_path)
        prompt = twelve_prompts().prompt_for(0)
        failed = PartEntry(7, "007.mp3", PartStatus.FAILED, reason="no", prompt=prompt)
        request.store.record(failed)
        added = _lacking(request, adds=True)
        made = {spec.prompt for spec in added.specs_for(added.missing(set()))}
        assert (len(made), prompt in made) == (11, False)

    def test_a_prompt_given_twice_is_made_twice(self, tmp_path: Path) -> None:
        # Tracks 5 to 12 of the script are made from one prompt; two are there.
        request = _request(tmp_path, prompts=_REAL)
        reel = _REAL.prompt_for(4)
        request.store.record(PartEntry(1, "001.mp3", PartStatus.READY, prompt=reel))
        held = PartSpec(reel, 2, PartTags("Reel", "Mix", "folk", 2, 12))
        added = _lacking(request, held, adds=True)
        specs = added.specs_for(added.missing({2}))
        assert (len(specs), [s.prompt for s in specs].count(reel)) == (10, 6)

    def test_a_number_is_free_when_nothing_has_it(self, tmp_path: Path) -> None:
        # 1: an entry. 3: held. 2 and 5: a file and a link. 9: an entry's file name.
        request = _request(tmp_path, fingerprint=UNPROMPTED)
        request.store.record(PartEntry(1, "009.mp3", PartStatus.PENDING))
        write_audio(request.store.write_target(2))
        request.store.write_target(5).symlink_to(tmp_path / "away.mp3")
        held = PartSpec("jig", 3, PartTags("Jig", "Mix", "folk", 3, 12))
        added = _lacking(request, held, adds=True)
        assert added.missing({3})[:5] == (4, 6, 7, 8, 10)


class TestSpecFor:
    def test_track_i_is_made_from_the_ith_variation(self, tmp_path: Path) -> None:
        spec = _request(tmp_path).specs_for((3,))[0]
        assert spec.prompt == twelve_prompts().prompt_for(2)

    def test_the_title_is_the_short_name(self, tmp_path: Path) -> None:
        tags = _request(tmp_path).specs_for((3,))[0].tags
        assert tags.title == "Jazz Variation 3"

    def test_the_tempo_and_key_come_from_the_prompt(self, tmp_path: Path) -> None:
        tags = _request(tmp_path, prompts=_REAL).specs_for((2,))[0].tags
        assert (tags.title, tags.bpm, tags.key) == ("Dreamwave", 100, "C")

    def test_no_two_tracks_of_an_album_share_a_name(self, tmp_path: Path) -> None:
        specs = _request(tmp_path, prompts=_REAL).specs_for(tuple(range(1, 13)))
        titles = [spec.tags.title for spec in specs]
        assert titles[4:] == ["Reel", *(f"Reel {n}" for n in range(2, 9))]

    def test_a_name_a_finished_track_carries_is_not_given_again(
        self, tmp_path: Path
    ) -> None:
        request = _request(tmp_path, 1, prompts=_REAL)
        write_audio(request.store.write_target(1), title="Dreamwave")
        assert request.specs_for((2,))[0].tags.title == "Dreamwave 2"

    def test_a_finished_track_that_cannot_be_read_stops_nothing(
        self, tmp_path: Path
    ) -> None:
        request = _request(tmp_path, 1, prompts=_REAL)
        request.store.write_target(1).unlink()
        assert request.specs_for((2,))[0].tags.title == "Dreamwave"

    def test_a_name_on_a_track_the_manifest_lacks_is_not_given_again(
        self, tmp_path: Path
    ) -> None:
        # Made, but its outcome could not be written to the manifest.
        request = _request(tmp_path, prompts=_REAL)
        write_audio(request.store.write_target(1), title="Dreamwave")
        assert request.specs_for((2,))[0].tags.title == "Dreamwave 2"

    def test_a_read_that_fails_is_logged(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        request = _request(tmp_path, 1, prompts=_REAL)
        request.store.write_target(1).write_bytes(b"ID3\x09\x00\x00\x00\x00\x00\x00")
        with caplog.at_level(logging.WARNING):
            assert request.specs_for((2,))[0].tags.title == "Dreamwave"
        assert "001.mp3" in caplog.text

    def test_a_prompt_that_names_nothing_is_numbered(self, tmp_path: Path) -> None:
        prompts = PromptSet(base="120 BPM", variations=())
        spec = _request(tmp_path, prompts=prompts).specs_for((4,))[0]
        assert spec.tags.title == "Track 4"

    def test_the_album_tag_is_the_album_name(self, tmp_path: Path) -> None:
        spec = _request(tmp_path, name="Focus Beats").specs_for((1,))[0]
        assert spec.tags.album == "Focus Beats"

    def test_the_genre_tag_is_the_style(self, tmp_path: Path) -> None:
        assert _request(tmp_path).specs_for((1,))[0].tags.genre == "techno"

    def test_the_track_position_is_index_of_twelve(self, tmp_path: Path) -> None:
        tags = _request(tmp_path).specs_for((7,))[0].tags
        assert (tags.index, tags.total) == (7, 12)

    @pytest.mark.parametrize(("ready", "total"), [((), 1), ((1, 2, 3), 3)])
    def test_one_track_counts_the_tracks_the_album_has(
        self, tmp_path: Path, ready: tuple[int, ...], total: int
    ) -> None:
        prompts = PromptSet(base="warm pads", variations=())
        request = _request(tmp_path, *ready, prompts=prompts)
        assert request.specs_for((1,))[0].tags.total == total

    def test_the_title_of_a_one_track_album_names_its_track(
        self, tmp_path: Path
    ) -> None:
        prompts = PromptSet(base="warm pads", variations=())
        request = replace(_request(tmp_path, prompts=prompts), title="Dawn")
        assert request.specs_for((1,))[0].tags.title == "Dawn"

    def test_a_base_only_prompt_set_titles_with_the_base(self, tmp_path: Path) -> None:
        prompts = PromptSet(base="warm pads", variations=())
        assert _request(tmp_path, prompts=prompts).specs_for((1,))[0].tags.title == (
            "Warm Pads"
        )
