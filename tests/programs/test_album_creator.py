"""Tests for ``AlbumCreator`` -- a ``music on`` request becomes a running creation."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.types_programs.prompts import PromptSet
from punt_vox.voxd.programs.album_creator import AlbumCreator
from punt_vox.voxd.programs.album_tags import TagQuery
from punt_vox.voxd.programs.catalog import Catalog
from punt_vox.voxd.programs.creation import Creations
from punt_vox.voxd.programs.filesystem_store import FilesystemProgramStore

from .conftest import FakeSleeper, QuietProducer, make_creations

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.voxd.daemon_settings import DaemonSettings

_ONE = PromptSet(base="one", variations=())


def _creator(tmp_path: Path) -> tuple[AlbumCreator, Catalog, Creations]:
    store = FilesystemProgramStore(tmp_path)
    catalog = Catalog(store.scan())
    creations = make_creations(QuietProducer())
    return AlbumCreator(catalog, store, creations), catalog, creations


def _creator_with_bad_settings(tmp_path: Path) -> tuple[AlbumCreator, Catalog]:
    def bad_settings() -> DaemonSettings:
        msg = "parts_at_once must be 3 to 5, got 9"
        raise ValueError(msg)

    store = FilesystemProgramStore(tmp_path)
    catalog = Catalog(store.scan())
    creations = Creations(QuietProducer(), FakeSleeper(), bad_settings)
    return AlbumCreator(catalog, store, creations), catalog


class TestCreate:
    async def test_refuses_a_request_without_prompts(self, tmp_path: Path) -> None:
        creator, catalog, _ = _creator(tmp_path)
        with pytest.raises(ValueError, match="music needs prompts"):
            creator.create(style="techno", vibe="calm", name=None, prompts=None)
        assert catalog.by_tags(TagQuery()) == ()

    async def test_makes_every_track_of_a_fresh_album(self, tmp_path: Path) -> None:
        creator, catalog, creations = _creator(tmp_path)
        creator.create(style="techno", vibe="calm", name=None, prompts=_ONE)
        await creations.join()
        (album,) = catalog.by_tags(TagQuery())
        assert len(album.ready_parts()) == 12

    async def test_locators_name_the_album_being_made(self, tmp_path: Path) -> None:
        creator, catalog, creations = _creator(tmp_path)
        creator.create(style="techno", vibe="calm", name=None, prompts=_ONE)
        held = creator.locators()
        await creations.join()
        assert held == frozenset(album.locator for album in catalog.by_tags(TagQuery()))

    async def test_a_bad_settings_file_mints_no_album(self, tmp_path: Path) -> None:
        creator, catalog = _creator_with_bad_settings(tmp_path)
        with pytest.raises(ValueError, match="parts_at_once"):
            creator.create(style="techno", vibe="calm", name=None, prompts=_ONE)
        assert catalog.by_tags(TagQuery()) == ()

    async def test_a_bad_settings_file_holds_no_track(self, tmp_path: Path) -> None:
        creator, _ = _creator_with_bad_settings(tmp_path)
        with pytest.raises(ValueError, match="parts_at_once"):
            creator.create(style="techno", vibe="calm", name=None, prompts=_ONE)
        assert creator.locators() == frozenset()

    async def test_shutdown_cancels_the_creation(self, tmp_path: Path) -> None:
        creator, catalog, creations = _creator(tmp_path)
        creator.create(style="techno", vibe="calm", name=None, prompts=_ONE)
        creator.shutdown()
        await creations.join()
        (album,) = catalog.by_tags(TagQuery())
        assert album.ready_parts() == ()
