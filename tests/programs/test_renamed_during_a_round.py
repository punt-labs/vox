"""What becomes of an album's id when folders change while a round looks for music."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING, Self, final

import pytest

from programs.conftest import seed_album
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_indexer import AlbumIndexer
from punt_vox.daemon.programs.catalog import Catalog
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.folder_tracks import FolderTracks

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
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


def _indexer(root: Path, change: Callable[[], object]) -> tuple[AlbumIndexer, Catalog]:
    """Return an indexer over the album ``_ID`` in the folder Mix, and its catalog.

    ``change`` runs in the first round.
    """
    (root / seed_album(root, 1, 2, album_id=_ID.value)).rename(root / "Mix")
    store = FilesystemProgramStore(root)
    catalog = Catalog(store.scan())
    catalog.follow(store)
    indexer = AlbumIndexer(catalog, store, ChangeSignal(), _Meanwhile(change))
    return indexer, catalog


def _listed(catalog: Catalog) -> dict[str, str]:
    """Return each album's folder by id."""
    return {album.id.value: album.locator for album in catalog.albums()}


async def _homes(root: Path, change: Callable[[], object]) -> dict[str, str]:
    """Return each album's folder after two rounds with ``change`` in the first."""
    indexer, catalog = _indexer(root, change)
    for _ in range(2):
        await indexer.refresh()
    return _listed(catalog)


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


async def test_a_copy_left_unlisted_is_explained_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    mix = tmp_path / "Mix"

    def change() -> None:
        shutil.copytree(mix, tmp_path / "Copy")
        (mix / "manifest.json").write_bytes(b"\xff")

    await _homes(tmp_path, change)
    said = [r.getMessage() for r in caplog.records if "a copy of it" in r.getMessage()]
    effect = "so a copy of it is not listed yet"
    reason = "manifest is not valid UTF-8: manifest.json"
    assert said == [f"music: cannot read the manifest of 'Mix', {effect}: {reason}"]


@pytest.mark.parametrize(
    ("rounds_unreadable", "keeps_id", "gets_new_id"),
    [(0, "Mix", "Copy"), (1, "Copy", "Mix")],
)
async def test_a_copy_whose_original_goes_unreadable_as_tags_are_read_is_left_alone(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    rounds_unreadable: int,
    keeps_id: str,
    gets_new_id: str,
) -> None:
    """The next round decides, whether or not the original can be read by then."""
    caplog.set_level("INFO")
    copy = tmp_path / "Copy"
    original = tmp_path / "Mix" / "manifest.json"
    indexer, catalog = _indexer(tmp_path, lambda: None)
    shutil.copytree(tmp_path / "Mix", copy)
    copied = (copy / "manifest.json").read_text()
    whole: list[str] = []
    read = FolderTracks.read

    def during(path: Path, paths: Iterable[Path]) -> FolderTracks:
        if path == copy and not whole:
            whole.append(original.read_text())
            original.write_bytes(b"\xff")
        return read(path, paths)

    monkeypatch.setattr(FolderTracks, "read", during)
    await indexer.refresh()
    assert (copy / "manifest.json").read_text() == copied
    assert "an album of its own" not in caplog.text

    for _ in range(rounds_unreadable):
        await indexer.refresh()
        assert _listed(catalog) == {_ID.value: "Copy"}
    original.write_text(whole[0])
    for _ in range(2):
        await indexer.refresh()
    listed = _listed(catalog)
    assert listed.pop(_ID.value) == keeps_id
    assert list(listed.values()) == [gets_new_id]
