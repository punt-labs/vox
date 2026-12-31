"""Tests for ``AlbumCreator``: a ``music create`` request becomes a creation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

import pytest

from punt_vox.core.types.programs.control import StartRequest
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.daemon.programs.album_creator import AlbumCreator
from punt_vox.daemon.programs.album_tags import TagQuery
from punt_vox.daemon.programs.catalog import Catalog
from punt_vox.daemon.programs.creation import Creations
from punt_vox.daemon.programs.filesystem_store import (
    FilesystemPartStore,
    FilesystemProgramStore,
)
from punt_vox.daemon.programs.producer_errors import (
    ProducerBadInputError,
    ProducerUnavailableError,
)
from punt_vox.daemon.wire_text import SafeText

from .conftest import FakeSleeper, QuietProducer, make_creations, seed_album
from .creation_fakes import GatedProducer, ScriptedProducer, twelve_prompts

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.album_manifest import AlbumManifest, ManifestDraft
    from punt_vox.daemon.programs.audio_tags import AudioTags
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.store import PartStore

_ONE = PromptSet(base="one", variations=())
_TWO = PromptSet(base="two", variations=())


_REFUSED = ProducerBadInputError("bad_prompt")


def _refusing_creator(
    tmp_path: Path, fault: Exception = _REFUSED
) -> tuple[AlbumCreator, Catalog, Creations]:
    """Return a creator whose provider answers the first prompt with ``fault``."""
    calls = iter([fault])
    store = FilesystemProgramStore(tmp_path)
    catalog = Catalog(store.scan())
    creations = make_creations(
        ScriptedProducer(lambda _index, _call: next(calls, None))
    )
    return AlbumCreator(catalog, store, creations), catalog, creations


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

    def tags_of(self, audio: Path) -> AudioTags:
        return self._inner.tags_of(audio)

    def length_of(self, audio: Path) -> int | None:
        return self._inner.length_of(audio)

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
        assert start.indices == (1,)

    async def test_one_prompt_makes_one_track(self, tmp_path: Path) -> None:
        creator, catalog, creations = _creator(tmp_path)
        creator.create(StartRequest(prompts=_ONE))
        await creations.join()
        (album,) = catalog.by_tags(TagQuery())
        assert len(album.ready_parts()) == 1

    async def test_the_same_one_prompt_again_makes_nothing(
        self, tmp_path: Path
    ) -> None:
        creator, _, creations = _creator(tmp_path)
        first = creator.create(StartRequest(prompts=_ONE))
        await creations.join()
        again = creator.create(StartRequest(prompts=_ONE))
        assert (again.album_id, again.indices) == (first.album_id, ())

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
            StartRequest(
                style="techno", vibe="calm", name=None, prompts=twelve_prompts()
            )
        )
        await creations.join()
        (album,) = catalog.by_tags(TagQuery())
        assert len(album.ready_parts()) == 12

    @pytest.mark.parametrize("program", ["a3f1c9", "Night Drive"])
    async def test_a_program_that_exists_gets_the_tracks_it_lacks(
        self, tmp_path: Path, program: str
    ) -> None:
        """Its own prompts were others; its name and tags stay."""
        seed_album(tmp_path, 1, 2, name="Night Drive", style="jazz")
        creator, catalog, creations = _creator(tmp_path)
        request = StartRequest(
            style="techno", program=program, prompts=twelve_prompts()
        )
        start = creator.create(request)
        await creations.join()
        (album,) = catalog.albums()
        # Numbers 3 to 12 are those of the missing tracks of its own script.
        assert start.indices == tuple(range(13, 25))
        assert len(album.ready_parts()) == 14
        assert (album.manifest.tags.name, album.manifest.tags.style) == (
            "Night Drive",
            "jazz",
        )

    @pytest.mark.parametrize("program", ["nothing", "bbbbbb", "../../etc"])
    async def test_an_unknown_program_makes_nothing(
        self, tmp_path: Path, program: str
    ) -> None:
        creator, catalog, _ = _creator(tmp_path)
        with pytest.raises(ValueError, match="no album named"):
            creator.create(StartRequest(program=program, prompts=_ONE))
        assert catalog.albums() == ()

    async def test_a_corrected_script_gets_the_title_of_an_album_with_no_track(
        self, tmp_path: Path
    ) -> None:
        creator, catalog, creations = _refusing_creator(tmp_path)
        refused = creator.create(StartRequest(name="Night", prompts=_ONE))
        await creations.join()
        corrected = creator.create(StartRequest(name="Night", prompts=_TWO))
        await creations.join()
        (album,) = catalog.albums()
        assert (corrected.album, corrected.indices) == ("Night", (1,))
        assert album.id.value == corrected.album_id != refused.album_id
        assert [folder.name for folder in tmp_path.iterdir()] == [album.locator]

    async def test_an_album_with_no_track_listed_that_another_made_is_kept(
        self, tmp_path: Path
    ) -> None:
        """Another computer that shares the folder lists its first when it ends."""
        locator = seed_album(tmp_path, name="Night")
        creator, _, creations = _creator(tmp_path)
        other = creator.create(StartRequest(name="Night", prompts=_TWO))
        await creations.join()
        assert other.album == "Night1"
        assert (tmp_path / locator / "manifest.json").exists()

    async def test_an_album_that_an_outage_left_empty_gives_its_title_up(
        self, tmp_path: Path
    ) -> None:
        creator, catalog, creations = _refusing_creator(
            tmp_path, ProducerUnavailableError("bad key")
        )
        creator.create(StartRequest(name="Night", prompts=_ONE))
        await creations.join()
        other = creator.create(StartRequest(name="Night", prompts=_TWO))
        await creations.join()
        assert (other.album, len(catalog.albums())) == ("Night", 1)

    async def test_a_first_manifest_that_cannot_be_written_leaves_no_orphan(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def full(_store: FilesystemPartStore) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(FilesystemPartStore, "save_manifest", full)
        creator, catalog, _ = _creator(tmp_path)
        with pytest.raises(OSError, match="disk full"):
            creator.create(StartRequest(name="Night", prompts=_ONE))
        assert (list(tmp_path.iterdir()), catalog.albums()) == ([], ())

    async def test_an_album_being_made_keeps_its_title(self, tmp_path: Path) -> None:
        creator, catalog, creations = _creator(tmp_path)
        creator.create(StartRequest(name="Night", prompts=_ONE))
        other = creator.create(StartRequest(name="Night", prompts=_TWO))
        await creations.join()
        assert (other.album, len(catalog.albums())) == ("Night1", 2)

    @pytest.mark.parametrize("name", ["001.mp3", "Mine.MP3", "demo.wav", ".a.mp3.tmp"])
    async def test_an_album_with_a_file_in_its_folder_is_never_removed(
        self, tmp_path: Path, name: str
    ) -> None:
        creator, catalog, creations = _refusing_creator(tmp_path)
        creator.create(StartRequest(name="Night", prompts=_ONE))
        await creations.join()
        (album,) = catalog.albums()
        kept = tmp_path / album.locator / name
        kept.write_bytes(b"the user's own")
        other = creator.create(StartRequest(name="Night", prompts=_TWO))
        await creations.join()
        assert other.album == "Night1"
        assert kept.read_bytes() == b"the user's own"

    async def test_an_album_whose_files_are_away_is_never_removed(
        self, tmp_path: Path
    ) -> None:
        """A file sync may have the tracks elsewhere, or not have brought them yet."""
        locator = seed_album(tmp_path, 1, name="Night")
        manifest = tmp_path / locator / "manifest.json"
        manifest.write_text(manifest.read_text().replace('"ready"', '"pending"'))
        creator, catalog, creations = _creator(tmp_path)
        other = creator.create(StartRequest(name="Night", prompts=_TWO))
        await creations.join()
        assert (other.album, len(catalog.albums())) == ("Night1", 2)

    async def test_a_track_that_could_not_be_recorded_keeps_its_album(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its audio is paid for and kept, even when it could not be saved."""

        def full(_store: FilesystemPartStore, _entry: PartEntry) -> None:
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(FilesystemPartStore, "record", full)
        creator, catalog, creations = _creator(tmp_path)
        first = creator.create(StartRequest(name="Night", prompts=_ONE))
        await creations.join()
        (album,) = catalog.albums()
        for audio in (tmp_path / album.locator).glob("*.mp3"):
            audio.unlink()
        creator.create(StartRequest(name="Night", prompts=_TWO))
        await creations.join()
        assert first.album_id in {found.id.value for found in catalog.albums()}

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
