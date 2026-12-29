"""Tests for ``AlbumCreator`` -- a ``music on`` request becomes a running creation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

import pytest

from punt_vox.core.types.programs.control import StartRequest
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.daemon.programs.album_creator import AlbumCreator
from punt_vox.daemon.programs.album_tags import TagQuery
from punt_vox.daemon.programs.catalog import Catalog
from punt_vox.daemon.programs.creation import Creations
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.wire_text import SafeText

from .conftest import FakeSleeper, QuietProducer, make_creations
from .creation_fakes import GatedProducer

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.album_manifest import AlbumManifest, ManifestDraft
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.store import PartStore

_ONE = PromptSet(base="one", variations=())


def _creator(tmp_path: Path) -> tuple[AlbumCreator, Catalog, Creations]:
    store = FilesystemProgramStore(tmp_path)
    catalog = Catalog(store.scan())
    creations = make_creations(QuietProducer())
    return AlbumCreator(catalog, store, creations), catalog, creations


def _creator_with_bad_settings(tmp_path: Path) -> tuple[AlbumCreator, Catalog]:
    def bad_settings() -> int:
        msg = "parts_at_once must be 3 to 5, got 9"
        raise ValueError(msg)

    store = FilesystemProgramStore(tmp_path)
    catalog = Catalog(store.scan())
    creations = Creations(QuietProducer(), FakeSleeper(), bad_settings, SafeText.scrub)
    return AlbumCreator(catalog, store, creations), catalog


@final
class _ManifestFailsOnceHeld:
    """A part store whose ``manifest`` raises once its album is being made."""

    __slots__ = ("_album_id", "_creations", "_inner")
    _inner: PartStore
    _creations: Creations
    _album_id: AlbumId

    def __new__(cls, inner: PartStore, creations: Creations) -> Self:
        self = super().__new__(cls)
        self._inner = inner
        self._creations = creations
        self._album_id = inner.manifest().id
        return self

    def ready_parts(self) -> tuple[Part, ...]:
        return self._inner.ready_parts()

    def next_index(self) -> int:
        return self._inner.next_index()

    def write_target(self, index: int) -> Path:
        return self._inner.write_target(index)

    def record(self, entry: PartEntry) -> None:
        self._inner.record(entry)

    def manifest(self) -> AlbumManifest:
        if self._album_id in self._creations.making():
            raise OSError(5, "Input/output error")
        return self._inner.manifest()

    def prepare(self) -> None:
        self._inner.prepare()


@final
class _StoreFailingAfterStart:
    """A program store whose opened albums fail a manifest read once held."""

    __slots__ = ("_creations", "_inner")
    _inner: FilesystemProgramStore
    _creations: Creations

    def __new__(cls, inner: FilesystemProgramStore, creations: Creations) -> Self:
        self = super().__new__(cls)
        self._inner = inner
        self._creations = creations
        return self

    def scan(self) -> tuple[Album, ...]:
        return self._inner.scan()

    def manifest_stamps(self) -> dict[str, tuple[int, int, int] | None]:
        return self._inner.manifest_stamps()

    def open(self, directory: str) -> PartStore:
        inner = self._inner.open(directory)
        return _ManifestFailsOnceHeld(inner, self._creations)

    def create(self, draft: ManifestDraft) -> PartStore:
        return self._inner.create(draft)

    def delete(self, directory: str) -> None:
        self._inner.delete(directory)


class TestCreate:
    async def test_a_started_creation_reads_no_manifest_after_it_starts(
        self, tmp_path: Path
    ) -> None:
        # Once the creation runs, a manifest read error must not turn the reply
        # for a running creation into a failure.
        creations = make_creations(GatedProducer())
        store = _StoreFailingAfterStart(FilesystemProgramStore(tmp_path), creations)
        creator = AlbumCreator(Catalog(store.scan()), store, creations)
        start = creator.create(
            StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
        )
        creations.shutdown()
        await creations.join()
        assert start.indices == tuple(range(1, 13))

    async def test_refuses_a_request_without_prompts(self, tmp_path: Path) -> None:
        creator, catalog, _ = _creator(tmp_path)
        with pytest.raises(ValueError, match="music needs prompts"):
            creator.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=None)
            )
        assert catalog.by_tags(TagQuery()) == ()

    async def test_makes_every_track_of_a_fresh_album(self, tmp_path: Path) -> None:
        creator, catalog, creations = _creator(tmp_path)
        creator.create(
            StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
        )
        await creations.join()
        (album,) = catalog.by_tags(TagQuery())
        assert len(album.ready_parts()) == 12

    async def test_making_names_the_album_being_made(self, tmp_path: Path) -> None:
        creator, catalog, creations = _creator(tmp_path)
        creator.create(
            StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
        )
        held = creator.making()
        await creations.join()
        assert held == frozenset(album.id for album in catalog.by_tags(TagQuery()))

    async def test_a_bad_settings_file_mints_no_album(self, tmp_path: Path) -> None:
        creator, catalog = _creator_with_bad_settings(tmp_path)
        with pytest.raises(ValueError, match="parts_at_once"):
            creator.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
        assert catalog.by_tags(TagQuery()) == ()

    async def test_a_bad_settings_file_holds_no_track(self, tmp_path: Path) -> None:
        creator, _ = _creator_with_bad_settings(tmp_path)
        with pytest.raises(ValueError, match="parts_at_once"):
            creator.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
        assert creator.making() == frozenset()

    async def test_shutdown_cancels_the_creation(self, tmp_path: Path) -> None:
        creator, catalog, creations = _creator(tmp_path)
        creator.create(
            StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
        )
        creator.shutdown()
        await creations.join()
        (album,) = catalog.by_tags(TagQuery())
        assert album.ready_parts() == ()
