"""Tests for :class:`CoverShelf` -- the files Lux reads covers from."""

from __future__ import annotations

import os
import stat
from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.music_player.album_cover import CoverShelf

if TYPE_CHECKING:
    from pathlib import Path

_JPEG = b"\xff\xd8\xff\xe0" + bytes(1_000)
_PNG = b"\x89PNG\r\n\x1a\n" + bytes(1_000)


def _names(shelf: Path) -> set[str]:
    return {path.name for path in shelf.iterdir()}


def test_a_picture_is_kept_as_a_private_file(tmp_path: Path) -> None:
    cover = CoverShelf(tmp_path / "covers").put([_JPEG])
    assert cover is not None
    assert (cover.suffix, cover.read_bytes()) == (".jpg", _JPEG)
    assert stat.S_IMODE(cover.stat().st_mode) == 0o600


def test_the_same_picture_is_written_once(tmp_path: Path) -> None:
    shelf = CoverShelf(tmp_path)
    first = shelf.put([_PNG])
    assert first is not None
    os.utime(first, (1, 1))
    assert shelf.put([_PNG]) == first
    assert first.stat().st_mtime == 1
    assert _names(tmp_path) == {first.name}


@pytest.mark.parametrize(
    "data", [b"", b"GIF89a", b"<svg/>", b"\xff\xd8", _JPEG + bytes(8 * 1024 * 1024)]
)
def test_anything_else_is_refused(tmp_path: Path, data: bytes) -> None:
    assert CoverShelf(tmp_path).put([data]) is None
    assert _names(tmp_path) == set()


def test_the_first_acceptable_picture_is_taken(tmp_path: Path) -> None:
    cover = CoverShelf(tmp_path).put([b"GIF89a", _PNG, _JPEG])
    assert cover is not None
    assert cover.suffix == ".png"


def test_the_oldest_covers_go_when_there_are_too_many(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(CoverShelf, "MAX_TOTAL", 2_500)
    shelf = CoverShelf(tmp_path)
    covers = [shelf.put([_JPEG + bytes([n])]) for n in range(5)]
    kept = [cover for cover in covers if cover is not None]
    for age, cover in enumerate(kept):
        os.utime(cover, (age, age))
    shelf.keep_only_recent({kept[0]})
    # The one in use stays, whatever its age; of the rest, the newest that fit.
    assert _names(tmp_path) == {kept[0].name, kept[3].name, kept[4].name}


def test_a_shelf_that_does_not_exist_needs_no_tidying(tmp_path: Path) -> None:
    CoverShelf(tmp_path / "covers").keep_only_recent(set())
    assert not (tmp_path / "covers").exists()


def test_a_fault_while_tidying_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    CoverShelf(tmp_path).keep_only_recent({tmp_path / "gone.jpg"})
    assert "could not tidy the covers" in caplog.text
