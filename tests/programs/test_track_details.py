"""Tests for :class:`TrackDetails` -- what a player shows of one track."""

from __future__ import annotations

import pytest

from punt_vox.daemon.programs.track_details import TrackDetails


def test_only_the_title_is_required() -> None:
    """A track whose file says nothing else still has a name."""
    assert TrackDetails("Track 2") == TrackDetails("Track 2", "", None)


@pytest.mark.parametrize("title", ["", "  "])
def test_a_blank_title_is_refused(title: str) -> None:
    """A row with no name cannot be told from a drawing fault."""
    with pytest.raises(ValueError, match="title"):
        TrackDetails(title)


def test_a_negative_length_is_refused() -> None:
    """A length below zero is a reading fault, not a short track."""
    with pytest.raises(ValueError, match="-1"):
        TrackDetails("Dreamwave", "100 BPM", -1)
