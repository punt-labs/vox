"""Tests for what one creation makes: the missing tracks and each one's spec."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.daemon.programs.album_tags import AlbumTags
from punt_vox.daemon.programs.creation import AlbumRequest
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry

from .conftest import seed_album
from .creation_fakes import twelve_prompts

if TYPE_CHECKING:
    from pathlib import Path


def _request(
    root: Path, *ready: int, prompts: PromptSet | None = None, name: str | None = None
) -> AlbumRequest:
    locator = seed_album(root, *ready, name=name)
    return AlbumRequest(
        store=FilesystemProgramStore(root).open(locator),
        tags=AlbumTags(style="techno", vibe="ambient"),
        prompts=prompts or twelve_prompts(),
    )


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


class TestUnrecordedAudio:
    def test_a_regular_file_is_recovered(self, tmp_path: Path) -> None:
        request = _request(tmp_path)
        request.store.write_target(3).write_bytes(b"audio")
        assert [e.index for e in request.unrecorded_audio(set())] == [3]

    def test_a_symlink_is_not_recovered(self, tmp_path: Path) -> None:
        request = _request(tmp_path)
        real = tmp_path / "elsewhere.mp3"
        real.write_bytes(b"audio")
        request.store.write_target(3).symlink_to(real)
        assert request.unrecorded_audio(set()) == ()


class TestSpecFor:
    def test_track_i_is_made_from_the_ith_variation(self, tmp_path: Path) -> None:
        spec = _request(tmp_path).spec_for(3)
        assert spec.prompt == twelve_prompts().prompt_for(2)

    def test_the_title_is_the_variation_clause(self, tmp_path: Path) -> None:
        assert _request(tmp_path).spec_for(3).tags.title == "jazz variation 3"

    def test_the_album_tag_is_the_album_name(self, tmp_path: Path) -> None:
        spec = _request(tmp_path, name="Focus Beats").spec_for(1)
        assert spec.tags.album == "Focus Beats"

    def test_the_genre_tag_is_the_style(self, tmp_path: Path) -> None:
        assert _request(tmp_path).spec_for(1).tags.genre == "techno"

    def test_the_track_position_is_index_of_twelve(self, tmp_path: Path) -> None:
        tags = _request(tmp_path).spec_for(7).tags
        assert (tags.index, tags.total) == (7, 12)

    def test_a_base_only_prompt_set_titles_with_the_base(self, tmp_path: Path) -> None:
        prompts = PromptSet(base="warm pads", variations=())
        assert _request(tmp_path, prompts=prompts).spec_for(1).tags.title == (
            "warm pads"
        )
