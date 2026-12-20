"""Tests for the refusal text of a ``play`` that found nothing to play."""

from __future__ import annotations

import pytest

from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.nothing_to_play import NothingToPlay


@pytest.mark.parametrize(
    ("matches", "text"),
    [
        ((), "no albums match the selection"),
        (("a",), "1 album matches, but none has a finished track"),
        (("a", "b"), "2 albums match, but none has a finished track"),
    ],
)
def test_for_query_counts_the_matches(matches: tuple[str, ...], text: str) -> None:
    assert NothingToPlay.for_query(matches) == text


def test_an_album_being_made_says_its_tracks_are_coming() -> None:
    text = NothingToPlay.for_album(AlbumId("a3f1c9"), being_made=True)
    assert text.endswith("its tracks are being made")


def test_an_album_nothing_makes_says_so() -> None:
    text = NothingToPlay.for_album(AlbumId("a3f1c9"), being_made=False)
    assert text == "album 'a3f1c9' has no finished tracks and none is being made"
