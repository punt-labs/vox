"""Tests for the shelves a Selection reads: live albums and fixed part sets."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

import pytest

from punt_vox.voxd.programs.catalog import Album
from punt_vox.voxd.programs.part import Part
from punt_vox.voxd.programs.selection_shelf import AlbumShelf, FixedShelf
from punt_vox.voxd.programs.store_errors import AlbumNotFoundError

from .conftest import InMemoryProgramStore, locator_of, make_manifest

if TYPE_CHECKING:
    from punt_vox.voxd.programs.manifest import ManifestDraft
    from punt_vox.voxd.programs.store import PartStore


@final
class UnreadableStore:
    """A program store whose every ``open`` raises the error it was given."""

    __slots__ = ("_error",)
    _error: Exception

    def __new__(cls, error: Exception) -> Self:
        self = super().__new__(cls)
        self._error = error
        return self

    def scan(self) -> tuple[Album, ...]:
        return ()

    def open(self, directory: str) -> PartStore:
        raise self._error

    def create(self, draft: ManifestDraft) -> PartStore:
        raise self._error

    def delete(self, directory: str) -> None:
        raise self._error


def _album_over(error: Exception) -> Album:
    manifest = make_manifest(1, 2)
    return Album(manifest, locator_of(manifest), UnreadableStore(error))


class TestAlbumShelf:
    def test_reads_the_albums_finished_parts(self) -> None:
        store = InMemoryProgramStore()
        store.preload(make_manifest(1, 2))
        (album,) = store.scan()
        assert [part.index for part in AlbumShelf(album).ready_parts()] == [1, 2]

    def test_sees_a_track_recorded_after_it_was_built(self) -> None:
        store = InMemoryProgramStore()
        manifest = make_manifest(1)
        store.preload(manifest)
        (album,) = store.scan()
        shelf = AlbumShelf(album)
        store.open(locator_of(manifest)).record(make_manifest(2).parts[0])
        assert len(shelf.ready_parts()) == 2

    @pytest.mark.parametrize(
        "error",
        [
            AlbumNotFoundError("no saved album"),
            OSError(13, "Permission denied"),
            ValueError("manifest: not a JSON object"),
        ],
    )
    def test_an_unreadable_album_is_an_empty_shelf(self, error: Exception) -> None:
        assert AlbumShelf(_album_over(error)).ready_parts() == ()

    @pytest.mark.parametrize(
        "error", [OSError(13, "Permission denied"), ValueError("torn manifest")]
    )
    def test_an_unreadable_album_is_logged_at_error_with_its_id(
        self, error: Exception, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.ERROR):
            AlbumShelf(_album_over(error)).ready_parts()
        errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
        assert any("a3f1c9" in message for message in errors)

    def test_locator_is_the_albums(self) -> None:
        album = _album_over(OSError("unused"))
        assert AlbumShelf(album).locator == album.locator

    def test_two_shelves_over_one_album_are_equal(self) -> None:
        album = _album_over(OSError("unused"))
        assert AlbumShelf(album) == AlbumShelf(album)


class TestFixedShelf:
    def test_returns_its_parts(self) -> None:
        parts = (Part("001.mp3", 1),)
        assert FixedShelf("album", parts).ready_parts() == parts
