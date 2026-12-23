"""Tests for the daemon's off-loop export manifest reader."""

from __future__ import annotations

from threading import get_ident
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.daemon.containment import ContainmentRoot
from punt_vox.daemon.programs.album_export_reader import AlbumExportReader
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

from .conftest import seed_album

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.library import MusicLibrary


class _CatalogOnly:
    """The one library call the reader makes after its off-loop read."""

    def __init__(self, album: Callable[[AlbumId], Album]) -> None:
        self.album = album


def _reader(album: Callable[[AlbumId], Album]) -> AlbumExportReader:
    return AlbumExportReader(cast("MusicLibrary", _CatalogOnly(album)))


async def test_catalogued_album_with_missing_manifest_is_still_a_fault(
    tmp_path: Path,
) -> None:
    locator = seed_album(tmp_path, 1)
    album = FilesystemProgramStore(tmp_path).scan()[0]
    album_dir = tmp_path / locator
    (album_dir / "manifest.json").unlink()
    loop_thread = get_ident()

    def require_album(album_id: AlbumId) -> Album:
        assert get_ident() == loop_thread
        assert album_id == album.id
        return album

    with pytest.raises(AlbumNotFoundError, match="no saved album"):
        await _reader(require_album).read(
            album, ContainmentRoot(album_dir, "part name")
        )


async def test_rejects_an_album_replaced_under_the_same_id(tmp_path: Path) -> None:
    locator = seed_album(tmp_path, 1)
    store = FilesystemProgramStore(tmp_path)
    album = store.scan()[0]
    replacement = store.scan()[0]
    assert album.id == replacement.id
    assert album is not replacement

    def require_album(album_id: AlbumId) -> Album:
        assert album_id == replacement.id
        return replacement

    with pytest.raises(ValueError, match="no album named"):
        await _reader(require_album).read(
            album, ContainmentRoot(tmp_path / locator, "part name")
        )
