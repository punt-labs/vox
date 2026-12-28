"""A folder of ordinary MP3s comes and goes in the catalog, and is never changed."""

from __future__ import annotations

import shutil
import time
from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.programs.album_binder import AlbumBinder
from punt_vox.daemon.programs.album_manifest import ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint, TagQuery
from punt_vox.daemon.programs.catalog import Catalog
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.plain_album import PlainAlbum
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

from .conftest import later, looked, write_mp3

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def catalog(store: FilesystemProgramStore) -> Catalog:
    """Return a catalog that follows the folders under the root."""
    catalog = Catalog(looked(store))
    catalog.follow(store)
    return catalog


def _names(catalog: Catalog) -> list[str]:
    return sorted(str(a.manifest.tags.name) for a in catalog.by_tags(TagQuery()))


def _seed(store: FilesystemProgramStore, name: str) -> str:
    """Save an empty vox album called ``name`` and return its folder."""
    draft = ManifestDraft(
        album_id=Catalog(looked(store)).mint_id(),
        tags=AlbumTags(style="techno", vibe="calm", name=name),
        fingerprint=PromptFingerprint.from_prompts("base", ()),
    )
    store.create(draft)
    return draft.locator


def test_a_folder_of_mp3s_is_listed_and_its_tracks_can_be_played(
    root: Path, store: FilesystemProgramStore
) -> None:
    folder = root / "Été à la plage"
    write_mp3(folder / "Zwei.mp3", album="Summer", genre="Bossa Nova", track="1/2")
    write_mp3(folder / "a first.mp3", album="Summer", genre="Bossa Nova", track="2/2")

    catalog = Catalog(looked(store))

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
    (album,) = looked(store)

    with pytest.raises(ValueError, match="cannot remove 'Summer': it is a folder"):
        album.delete()

    assert file.read_bytes() == before


class TestWithoutARestart:
    def test_a_folder_appears_and_disappears(
        self, root: Path, store: FilesystemProgramStore, catalog: Catalog
    ) -> None:
        assert _names(catalog) == []
        write_mp3(root / "Summer" / "one.mp3")
        store.look()
        assert _names(catalog) == ["Summer"]
        shutil.rmtree(root / "Summer")
        assert _names(catalog) == []

    def test_an_album_whose_mp3s_have_gone_disappears(
        self, root: Path, store: FilesystemProgramStore, catalog: Catalog
    ) -> None:
        file = write_mp3(root / "Summer" / "one.mp3")
        (root / "Summer" / "notes.txt").write_text("x")
        store.look()
        assert _names(catalog) == ["Summer"]
        file.unlink()
        store.look()
        assert _names(catalog) == []

    def test_new_tags_reach_the_entry_already_held(
        self, root: Path, store: FilesystemProgramStore, catalog: Catalog
    ) -> None:
        write_mp3(root / "Summer" / "one.mp3", album="Before")
        store.look()
        (held,) = catalog.by_tags(TagQuery())
        write_mp3(root / "Summer" / "one.mp3", album="After")
        store.look()
        assert _names(catalog) == ["After"]
        assert catalog.holds(held)
        assert held.read().tags.name == "After"

    def test_queries_alone_find_it(
        self,
        root: Path,
        catalog: Catalog,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr("punt_vox.daemon.programs.plain_folders._LOOK_SECONDS", 0.0)
        write_mp3(root / "Summer" / "one.mp3")
        deadline = time.monotonic() + 20
        while _names(catalog) == [] and time.monotonic() < deadline:
            time.sleep(0.01)
        assert _names(catalog) == ["Summer"]

    def test_a_torn_manifest_ends_the_plain_album(
        self, root: Path, store: FilesystemProgramStore, catalog: Catalog
    ) -> None:
        write_mp3(root / "Summer" / "one.mp3")
        store.look()
        assert _names(catalog) == ["Summer"]
        (root / "Summer" / "manifest.json").write_text("{torn")
        assert _names(catalog) == []


class TestBesideVoxAlbums:
    def test_a_vox_album_with_a_torn_manifest_stays_unreadable(
        self, root: Path, store: FilesystemProgramStore
    ) -> None:
        folder = _seed(store, "Night")
        write_mp3(root / folder / "My song.mp3")
        catalog = Catalog(looked(store))
        catalog.follow(store)
        (root / folder / "manifest.json").write_text("{torn")
        store.look()
        (album,) = catalog.by_tags(TagQuery())
        assert not album.is_plain
        with pytest.raises(ValueError, match="Expecting property name"):
            album.read()

    def test_a_vox_album_does_not_open_as_the_plain_one_in_its_folder(
        self, root: Path, store: FilesystemProgramStore
    ) -> None:
        folder = _seed(store, "Night")
        write_mp3(root / folder / "My song.mp3")
        (vox,) = looked(store)
        (root / folder / "manifest.json").unlink()
        (plain,) = looked(store)
        assert plain.id == PlainAlbum.id_of(folder)
        assert [part.identity for part in plain.ready_parts()] == ["My song.mp3"]
        with pytest.raises(AlbumNotFoundError):
            vox.read()


class TestCreation:
    TAGS = AlbumTags(style="jazz", vibe="calm", name="Summer")
    PROMPTS = PromptFingerprint.from_prompts("other", ())

    def test_into_a_plain_album_is_refused(
        self, root: Path, store: FilesystemProgramStore
    ) -> None:
        for n in range(12):  # as many as a full vox album, which would resume
            write_mp3(root / "Summer" / f"{n}.mp3")
        binder = AlbumBinder(Catalog(looked(store)), store)
        with pytest.raises(ValueError, match="cannot add tracks to 'Summer': it is"):
            binder.bind(self.TAGS, self.PROMPTS)
        assert [path.name for path in root.iterdir()] == ["Summer"]
        assert len(list((root / "Summer").iterdir())) == 12

    def test_resumes_the_vox_album_of_the_same_name(
        self, root: Path, store: FilesystemProgramStore
    ) -> None:
        write_mp3(root / "A folder" / "1.mp3", album="Summer")
        folder = _seed(store, "Summer")
        binder = AlbumBinder(Catalog(looked(store)), store)
        bound = binder.bind(self.TAGS, PromptFingerprint.from_prompts("base", ()))
        assert bound.locator == folder


def test_the_id_is_the_same_after_a_restart(root: Path) -> None:
    write_mp3(root / "Summer" / "one.mp3")
    ids = [looked(FilesystemProgramStore(root, later))[0].id for _ in range(2)]
    assert ids[0] == ids[1]
