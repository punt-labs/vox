"""What becomes of an album's id when folders change while a round looks for music."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING, Self, final

from programs.conftest import seed_album
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_indexer import AlbumIndexer
from punt_vox.daemon.programs.catalog import Catalog
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.daemon.programs.creation.unrecorded_track import UnrecordedTrack

_ID = AlbumId("a3f1c9")


@final
class _Meanwhile:
    """Change the folders once, when the round has noted where each album is."""

    _change: Callable[[], object]
    _is_done: bool

    def __new__(cls, change: Callable[[], object]) -> Self:
        self = super().__new__(cls)
        self._change = change
        self._is_done = False
        return self

    def unrecorded(self, album_id: AlbumId) -> tuple[UnrecordedTrack, ...]:
        if not self._is_done:
            self._is_done = True
            self._change()
        return ()


async def _homes(root: Path, change: Callable[[], object]) -> dict[str, str]:
    """Return each album's folder by id, after two rounds with ``change`` in the first.

    The album ``_ID`` starts in the folder Mix.
    """
    (root / seed_album(root, 1, 2, album_id=_ID.value)).rename(root / "Mix")
    store = FilesystemProgramStore(root)
    catalog = Catalog(store.scan())
    catalog.follow(store)
    indexer = AlbumIndexer(catalog, store, ChangeSignal(), _Meanwhile(change))
    for _ in range(2):
        await indexer.refresh()
    return {album.id.value: album.locator for album in catalog.albums()}


async def test_a_renamed_album_keeps_its_id(tmp_path: Path) -> None:
    mix = tmp_path / "Mix"
    homes = await _homes(tmp_path, lambda: mix.rename(tmp_path / "Renamed"))
    assert homes == {_ID.value: "Renamed"}


async def test_a_renamed_album_keeps_its_id_when_another_takes_the_old_name(
    tmp_path: Path,
) -> None:
    mix = tmp_path / "Mix"

    def change() -> None:
        mix.rename(tmp_path / "Renamed")
        (tmp_path / seed_album(tmp_path, 1, album_id="bbbbbb")).rename(mix)

    assert await _homes(tmp_path, change) == {_ID.value: "Renamed", "bbbbbb": "Mix"}


async def test_a_renamed_album_keeps_its_id_when_the_old_folder_cannot_be_read(
    tmp_path: Path,
) -> None:
    mix = tmp_path / "Mix"

    def change() -> None:
        mix.rename(tmp_path / "Renamed")
        mix.mkdir()
        (mix / "manifest.json").write_text("{")

    assert await _homes(tmp_path, change) == {_ID.value: "Renamed"}


async def test_a_copy_beside_its_original_gets_an_id_of_its_own(tmp_path: Path) -> None:
    mix = tmp_path / "Mix"
    homes = await _homes(tmp_path, lambda: shutil.copytree(mix, tmp_path / "Copy"))
    assert homes.pop(_ID.value) == "Mix"
    assert list(homes.values()) == ["Copy"]
