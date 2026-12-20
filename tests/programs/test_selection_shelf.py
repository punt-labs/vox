"""Tests for the shelves a Selection reads: live albums and fixed part sets."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

import pytest

from punt_vox.daemon.programs.catalog import Album
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.selection_shelf import AlbumShelf, FixedShelf
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

from .conftest import (
    FlakyProgramStore,
    InMemoryProgramStore,
    locator_of,
    make_manifest,
    seed_album,
)

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.album_manifest import ManifestDraft
    from punt_vox.daemon.programs.store import PartStore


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

    def manifest_stamps(self) -> dict[str, tuple[int, int, int] | None]:
        return {}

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


class TestReadFault:
    """A manifest that cannot be read for a while is not an album that is gone."""

    def test_a_read_fault_keeps_the_last_parts_read(self) -> None:
        store = FlakyProgramStore(make_manifest(1, 2))
        (album,) = store.scan()
        shelf = AlbumShelf(album)
        shelf.ready_parts()
        store.failure = OSError(5, "Input/output error")
        assert [part.index for part in shelf.ready_parts()] == [1, 2]

    def test_a_read_fault_names_the_album_and_the_error(self) -> None:
        store = FlakyProgramStore(make_manifest(1))
        (album,) = store.scan()
        shelf = AlbumShelf(album)
        shelf.ready_parts()  # a good read first: its parts keep playing
        store.failure = OSError(5, "Input/output error")
        shelf.ready_parts()
        assert (
            shelf.fault == "could not read album a3f1c9: [Errno 5] Input/output error"
        )

    def test_a_read_fault_names_no_host_path(self) -> None:
        store = FlakyProgramStore(make_manifest(1))
        (album,) = store.scan()
        shelf = AlbumShelf(album)
        store.failure = OSError(13, "Permission denied", "/home/jim/music/m.json")
        shelf.ready_parts()
        assert shelf.fault is not None
        assert "/home/jim" not in shelf.fault

    def test_a_manifest_that_is_a_directory_names_no_host_path(
        self, tmp_path: Path
    ) -> None:
        locator = seed_album(tmp_path, 1)
        (album,) = FilesystemProgramStore(tmp_path).scan()
        shelf = AlbumShelf(album)
        path = tmp_path / locator / "manifest.json"
        path.unlink()
        path.mkdir()
        shelf.ready_parts()
        assert shelf.fault is not None
        assert str(tmp_path) not in shelf.fault

    def test_a_good_read_clears_the_fault(self) -> None:
        store = FlakyProgramStore(make_manifest(1))
        (album,) = store.scan()
        shelf = AlbumShelf(album)
        store.failure = ValueError("torn manifest")
        shelf.ready_parts()
        store.failure = None
        shelf.ready_parts()
        assert shelf.fault is None

    def test_a_deleted_album_is_gone_not_faulted(self) -> None:
        shelf = AlbumShelf(_album_over(AlbumNotFoundError("no saved album")))
        shelf.ready_parts()
        assert shelf.fault is None

    def test_a_playing_album_that_goes_is_reported_as_gone(self) -> None:
        # Status reads the shelf's fault: music that stopped must say why.
        store = FlakyProgramStore(make_manifest(1))
        (album,) = store.scan()
        shelf = AlbumShelf(album)
        shelf.ready_parts()
        store.failure = AlbumNotFoundError("no saved album")
        shelf.ready_parts()
        assert shelf.fault == "album a3f1c9 is gone: no saved album"

    def test_a_gone_album_plays_nothing(self) -> None:
        store = FlakyProgramStore(make_manifest(1))
        (album,) = store.scan()
        shelf = AlbumShelf(album)
        shelf.ready_parts()
        store.failure = AlbumNotFoundError("no saved album")
        assert shelf.ready_parts() == ()

    def test_a_failed_first_read_says_no_parts_were_read(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Nothing was ever read, so nothing can keep playing from this album.
        store = FlakyProgramStore(make_manifest(1))
        (album,) = store.scan()
        shelf = AlbumShelf(album)
        store.failure = OSError(5, "Input/output error")
        with caplog.at_level(logging.ERROR):
            shelf.ready_parts()
        messages = " ".join(r.getMessage() for r in caplog.records)
        expected = (
            "could not read album a3f1c9: [Errno 5] Input/output error;"
            " no parts read yet"
        )
        assert (shelf.fault, "playing" in messages) == (expected, False)

    def test_a_standing_fault_is_logged_once(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = FlakyProgramStore(make_manifest(1))
        (album,) = store.scan()
        shelf = AlbumShelf(album)
        store.failure = OSError(5, "Input/output error")
        with caplog.at_level(logging.ERROR):
            for _ in range(5):  # every pick and status poll reads again
                shelf.ready_parts()
        assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 1

    def test_a_new_fault_after_recovery_is_logged_again(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = FlakyProgramStore(make_manifest(1))
        (album,) = store.scan()
        shelf = AlbumShelf(album)
        with caplog.at_level(logging.ERROR):
            store.failure = OSError(5, "Input/output error")
            shelf.ready_parts()
            store.failure = None
            shelf.ready_parts()
            store.failure = OSError(5, "Input/output error")
            shelf.ready_parts()
        assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 2

    def test_a_fixed_shelf_has_no_fault(self) -> None:
        assert FixedShelf("album", ()).fault is None


class TestFixedShelf:
    def test_returns_its_parts(self) -> None:
        parts = (Part("001.mp3", 1),)
        assert FixedShelf("album", parts).ready_parts() == parts
