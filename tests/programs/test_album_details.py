"""Tests for :class:`AlbumDetails` -- which cover shows while a track plays."""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.daemon.programs.album_details import AlbumDetails

_ONE, _THREE = Path("one.jpg"), Path("three.png")


@pytest.mark.parametrize(
    ("position", "cover"), [(3, _THREE), (1, _ONE), (2, _ONE), (None, _ONE), (9, _ONE)]
)
def test_the_tracks_own_cover_else_the_first_on_the_album(
    position: int | None, cover: Path
) -> None:
    assert AlbumDetails(covers=(_ONE, None, _THREE)).cover_of(position) == cover


def test_an_album_without_covers_has_none() -> None:
    assert AlbumDetails(covers=(None, None)).cover_of(1) is None
