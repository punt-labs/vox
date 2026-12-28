"""A folder of ordinary MP3s is in the catalog and its tracks can be played."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.programs.album_tags import TagQuery
from punt_vox.daemon.programs.catalog import Catalog

from .conftest import write_mp3

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore


def test_a_folder_of_mp3s_is_listed_and_its_tracks_can_be_played(
    root: Path, store: FilesystemProgramStore
) -> None:
    folder = root / "Été à la plage"
    write_mp3(folder / "Zwei.mp3", album="Summer", genre="Bossa Nova", track="1/2")
    write_mp3(folder / "a first.mp3", album="Summer", genre="Bossa Nova", track="2/2")

    catalog = Catalog(store.scan())

    (album,) = catalog.by_tags(TagQuery())
    assert album.manifest.tags.name == "Summer"
    assert album.manifest.tags.style == "Bossa Nova"
    assert [part.identity for part in catalog.select(TagQuery()).playable_pool()] == [
        "Été à la plage/Zwei.mp3",
        "Été à la plage/a first.mp3",
    ]


def test_remove_is_refused_and_the_folder_stays(
    root: Path, store: FilesystemProgramStore
) -> None:
    file = write_mp3(root / "Summer" / "one.mp3")
    before = file.read_bytes()
    (album,) = store.scan()

    with pytest.raises(ValueError, match="cannot remove 'Summer': it is a folder"):
        album.delete()

    assert file.read_bytes() == before
