"""Tests for ``SavedAlbums`` -- the saved crate as every music surface reports it.

A pure renderer, asserted directly on its three output shapes. The marker
argument is the only thing a surface varies: the ``music`` tool announces the
crate in its ``♪`` DJ voice, the ``vox music`` CLI plainly, and both must list
the same albums with the same fields.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from punt_vox.core.music_catalog_view import SavedAlbums
from punt_vox.core.types.programs.control import ProgramSummary
from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.daemon.programs.types import AlbumListRow

_EMPTY = ProgramSummary(id="a", style="klezmer", vibe="bright", format="music", ready=0)


def _summary(album_id: str, name: str | None = None) -> ProgramSummary:
    return ProgramSummary(
        id=album_id,
        style="klezmer",
        vibe="bright",
        format="music",
        ready=3,
        total=4,
        name=name,
    )


class TestSavedAlbumsAnnounced:
    """The crate as ``list`` announces it."""

    def test_empty_crate_says_so(self) -> None:
        assert SavedAlbums.marked([]).announced() == "♪ No saved albums."

    def test_counts_the_albums(self) -> None:
        listing = SavedAlbums.marked([_summary("a"), _summary("b")]).announced()
        assert listing.splitlines()[0] == "♪ 2 saved album(s):"

    def test_marks_every_album_line(self) -> None:
        listing = SavedAlbums.marked([_summary("a"), _summary("b")]).announced()
        assert [line.startswith("  ♪ ") for line in listing.splitlines()[1:]] == [
            True,
            True,
        ]

    def test_an_unmarked_surface_gets_the_same_listing_without_the_mark(self) -> None:
        """The CLI's plain voice differs only by the marker, never by content."""
        summaries = [_summary("a"), _summary("b")]
        plain = SavedAlbums(summaries).announced()
        assert plain == SavedAlbums.marked(summaries).announced().replace("♪ ", "")

    def test_an_unmarked_empty_crate_says_so_plainly(self) -> None:
        assert SavedAlbums([]).announced() == "No saved albums."


class TestSavedAlbumsAppendedTo:
    """The crate as a bare ``play`` with no history appends it to the reject."""

    def test_empty_crate_leaves_the_message_bare(self) -> None:
        assert SavedAlbums([]).appended_to("nothing played yet") == "nothing played yet"

    def test_keeps_the_message_as_the_first_line(self) -> None:
        text = SavedAlbums([_summary("a")]).appended_to("nothing played yet")
        assert text.splitlines()[0] == "nothing played yet"

    def test_lists_the_albums_under_a_heading(self) -> None:
        text = SavedAlbums([_summary("a")]).appended_to("nothing played yet")
        assert text.splitlines()[1] == "saved albums:"

    def test_album_lines_are_not_marquee_marked(self) -> None:
        """The reject is an error envelope, not a DJ announcement."""
        text = SavedAlbums([_summary("a")]).appended_to("nothing played yet")
        assert "♪" not in text


class TestSavedAlbumsToWire:
    """The ``programs`` records a reply carries."""

    def test_empty_crate_is_an_empty_list(self) -> None:
        assert SavedAlbums([]).to_wire() == []

    def test_carries_every_reported_field(self) -> None:
        assert SavedAlbums([_failed_summary()]).to_wire() == [
            {
                "id": "a",
                "style": "klezmer",
                "vibe": "bright",
                "name": "Set",
                "format": "music",
                "ready": 3,
                "total": 4,
                "failed": 1,
                "last_failure": "bad_prompt",
                "unrecorded": ["track 4 was made but not recorded: disk full"],
                "error": None,
                "making": False,
                "unmade": 0,
                "last_unmade": None,
            }
        ]

    def test_reports_an_untitled_album_with_a_null_name(self) -> None:
        assert SavedAlbums([_summary("a")]).to_wire()[0]["name"] is None


class TestFailedTracksInTheListing:
    def test_a_line_names_the_failed_count_and_last_reason(self) -> None:
        listing = SavedAlbums([_failed_summary()]).announced()
        assert "1 failed (last: bad_prompt)" in listing.splitlines()[1]

    def test_an_unrecorded_track_is_listed_under_its_album(self) -> None:
        listing = SavedAlbums([_failed_summary()]).announced()
        assert listing.splitlines()[2] == (
            "    track 4 was made but not recorded: disk full"
        )

    def test_an_unreadable_album_is_listed_with_its_error(self) -> None:
        album = ProgramSummary(
            id="a",
            style="klezmer",
            vibe="bright",
            format="music",
            ready=0,
            error="ValueError: manifest is not valid JSON",
        )
        assert SavedAlbums([album]).announced().splitlines()[1] == (
            "  klezmer--bright [a] — unreadable: ValueError: manifest is not valid JSON"
            " [music]"
        )

    def test_unmade_tracks_are_listed_with_how_to_retry(self) -> None:
        album = ProgramSummary(
            id="a",
            style="klezmer",
            vibe="bright",
            format="music",
            ready=11,
            total=11,
            unmade=1,
            last_unmade="429 Too Many Requests",
        )
        assert SavedAlbums([album]).announced().splitlines()[1] == (
            "  klezmer--bright [a] — 11/11 part(s), 1 not made"
            " (429 Too Many Requests); run music create to retry [music]"
        )

    @pytest.mark.parametrize(
        ("album", "rest"),
        [
            (_EMPTY, ", no tracks were made; run music create again"),
            (replace(_EMPTY, making=True), ", being made"),
            (
                replace(_EMPTY, unmade=1, last_unmade="offline"),
                ", 1 not made (offline); run music create to retry",
            ),
            (replace(_EMPTY, unrecorded=("track 1 was made, not saved",)), ""),
        ],
        ids=["nothing-known", "being-made", "unmade", "not-recorded"],
    )
    def test_an_album_with_no_tracks_says_what_to_do(
        self, album: ProgramSummary, rest: str
    ) -> None:
        assert album.display_line() == (
            f"klezmer--bright [a] — 0/0 part(s){rest} [music]"
        )

    def test_a_line_without_failures_says_nothing_of_them(self) -> None:
        listing = SavedAlbums([_summary("a")]).announced()
        assert "failed" not in listing


def _failed_summary() -> ProgramSummary:
    return ProgramSummary(
        id="a",
        style="klezmer",
        vibe="bright",
        format="music",
        ready=3,
        total=4,
        name="Set",
        failed=1,
        last_failure="bad_prompt",
        unrecorded=("track 4 was made but not recorded: disk full",),
    )


class TestCreationFieldsReachTheListPayload:
    """``making`` and ``unmade`` survive daemon row -> client -> list payload."""

    @staticmethod
    def _row() -> AlbumListRow:
        return {
            "id": "a3f1c9",
            "style": "klezmer",
            "vibe": "bright",
            "name": "mix",
            "format": "music",
            "ready": 3,
            "total": 3,
            "failed": 0,
            "last_failure": None,
            "unrecorded": [],
            "error": None,
            "making": True,
            "unmade": 2,
            "last_unmade": "429 Too Many Requests",
            "created": "2026-01-01T00:00:00Z",
        }

    def test_the_client_keeps_what_the_daemon_sent(self) -> None:
        summary = ProgramSummary.from_wire(
            JsonObject.coerce(dict(self._row()), "program_list.programs")
        )
        assert (summary.making, summary.unmade, summary.last_unmade) == (
            True,
            2,
            "429 Too Many Requests",
        )

    def test_the_list_payload_carries_them(self) -> None:
        summary = ProgramSummary.from_wire(
            JsonObject.coerce(dict(self._row()), "program_list.programs")
        )
        (record,) = SavedAlbums.marked([summary]).to_wire()
        assert (record["making"], record["unmade"]) == (True, 2)

    def test_the_announced_line_says_the_album_is_being_made(self) -> None:
        summary = ProgramSummary(
            id="a3f1c9",
            style="klezmer",
            vibe="bright",
            format="music",
            ready=3,
            total=3,
            making=True,
        )
        assert "being made" in SavedAlbums.marked([summary]).announced()
