"""Tests for ``PartsStore`` -- what the last read of each album's parts left held."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.music_player.parts_store import PartsState, PartsStore
from punt_vox.daemon.programs.album_details import AlbumDetails
from punt_vox.daemon.programs.album_id import AlbumId

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]


def test_an_unread_album_has_no_parts() -> None:
    store, unread = PartsStore(), AlbumId("aa11bb")

    assert store.get(unread) == ()
    assert store.details(unread) == AlbumDetails()
    assert store.state(unread) is PartsState.UNREAD


def test_each_album_gets_its_live_ready_part_count(album_of: AlbumFactory) -> None:
    one = album_of("aa11bb", name="One", tracks=0, on_disk=5)
    two = album_of("cc22dd", name="Two", tracks=0, on_disk=12)
    store = PartsStore()

    store.read((one, two))

    assert [len(store.get(album.id)) for album in (one, two)] == [5, 12]
    assert store.state(one.id) is PartsState.READ


def test_a_later_read_replaces_the_earlier_parts(album_of: AlbumFactory) -> None:
    album = album_of("aa11bb", tracks=0, on_disk=3)
    store = PartsStore()
    store.read((album,))
    assert len(store.get(album.id)) == 3

    store.read((album_of("aa11bb", tracks=0, on_disk=7),))
    assert len(store.get(album.id)) == 7


def test_an_album_that_is_not_read_again_is_forgotten(album_of: AlbumFactory) -> None:
    one, two = album_of("aa11bb", name="One"), album_of("cc22dd", name="Two")
    store = PartsStore()
    store.read((one,))
    store.read((two,))

    assert store.state(one.id) is PartsState.UNREAD


def test_an_album_deleted_before_its_first_read_has_no_parts(
    album_of: AlbumFactory,
) -> None:
    kept = album_of("aa11bb", name="Kept", tracks=0, on_disk=4)
    gone = album_of("cc22dd", name="Gone", fails_with=LookupError("deleted"))
    store = PartsStore()

    store.read((kept, gone))

    assert len(store.get(kept.id)) == 4
    assert store.get(gone.id) == ()
    assert store.state(gone.id) is PartsState.DELETED


def test_a_deleted_album_keeps_the_parts_last_read(album_of: AlbumFactory) -> None:
    # Its part sounds on to the end, so the list the user sees stays too.
    kept = album_of("aa11bb", name="Kept", tracks=0, on_disk=4)
    first_pass = album_of("cc22dd", name="Gone", tracks=0, on_disk=2)
    store = PartsStore()
    store.read((kept, first_pass))
    assert [len(store.get(album.id)) for album in (kept, first_pass)] == [4, 2]

    gone = album_of("cc22dd", name="Gone", fails_with=LookupError("deleted"))
    store.read((kept, gone))
    assert [len(store.get(album.id)) for album in (kept, gone)] == [4, 2]
    assert store.state(gone.id) is PartsState.DELETED


def test_a_deletion_is_logged_as_a_warning_once(
    album_of: AlbumFactory, caplog: pytest.LogCaptureFixture
) -> None:
    gone = album_of("cc22dd", fails_with=LookupError("deleted"))
    store = PartsStore()
    for _ in range(3):
        store.read((gone,))
    [record] = [r for r in caplog.records if "no longer on disk" in r.getMessage()]
    assert record.levelno == logging.WARNING


def test_a_real_fault_propagates_and_keeps_the_parts_last_read(
    album_of: AlbumFactory,
) -> None:
    album = album_of("aa11bb", name="Blip", tracks=0, on_disk=2)
    store = PartsStore()
    store.read((album,))

    with pytest.raises(OSError, match="EMFILE"):
        store.read((album_of("aa11bb", name="Blip", fails_with=OSError("EMFILE")),))
    assert len(store.get(album.id)) == 2
    assert store.state(album.id) is PartsState.UNREADABLE
