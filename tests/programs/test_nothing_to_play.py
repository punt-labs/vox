"""Tests for the refusal text of a ``play`` that found nothing to play."""

from __future__ import annotations

import pytest

from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.nothing_to_play import (
    AlbumNotPlayableError,
    NothingToPlay,
    PlayRefusal,
)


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


@pytest.mark.parametrize(
    ("reason", "text"),
    [
        (PlayRefusal.MISSING, "no album with id 'a3f1c9'"),
        (
            PlayRefusal.EMPTY,
            "album 'a3f1c9' has no finished tracks and none is being made",
        ),
        (
            PlayRefusal.BEING_MADE,
            "album 'a3f1c9' has no finished tracks yet; its tracks are being made",
        ),
    ],
)
def test_a_refused_album_says_why(reason: PlayRefusal, text: str) -> None:
    assert str(AlbumNotPlayableError(AlbumId("a3f1c9"), reason)) == text


def test_a_known_cause_is_what_a_person_reads() -> None:
    refused = AlbumNotPlayableError(
        AlbumId("a3f1c9"), PlayRefusal.UNREADABLE, "could not read it: denied"
    )
    assert str(refused) == "could not read it: denied"
