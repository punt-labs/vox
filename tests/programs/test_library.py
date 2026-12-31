"""Tests for ``MusicLibrary`` -- find, describe, remove and resolve saved albums.

The library shares one live ``Catalog`` with the ``ProgramService`` over a real
filesystem store under ``tmp_path``.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING, NamedTuple

import pytest

from punt_vox.daemon.containment import ContainmentRoot
from punt_vox.daemon.programs.album_export_reader import AlbumExportReader
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_manifest import ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.library import MusicLibrary
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.part_location import PartLocation

from .conftest import make_service, seed_album

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.service import ProgramService

_PADS = AlbumId("a3f1c9")
_HOSTILE_PARTS = ["/etc/passwd", "../../../etc/x", "a/b.mp3", "..", "", "n\x00.mp3"]
_HOSTILE_IDENTITIES = ["../../../etc/passwd", "a/b.mp3", ".."]


class _Fx(NamedTuple):
    """A service + a library sharing one catalog rooted under ``tmp_path``."""

    library: MusicLibrary
    service: ProgramService
    root: Path


def _fx(tmp_path: Path) -> _Fx:
    """Return the library of the albums already saved under ``tmp_path``."""
    root = tmp_path / "programs"
    service = make_service(root)
    return _Fx(MusicLibrary(service.catalog, root), service, root)


def _pads(tmp_path: Path) -> tuple[_Fx, Path]:
    """Return a library holding the one-track album ``pads``, and its folder."""
    root = tmp_path / "programs"
    folder = root / seed_album(root, 1, name="pads", album_id=_PADS.value)
    return _fx(tmp_path), folder


class TestNamed:
    @pytest.mark.parametrize("ref", ["a3f1c9", "pads", " pads "])
    def test_an_id_or_a_name_finds_the_album(self, tmp_path: Path, ref: str) -> None:
        fx, _ = _pads(tmp_path)
        assert fx.library.named(ref).id == _PADS

    @pytest.mark.parametrize("ref", ["techno", "abcdef", "../../etc"])
    def test_anything_else_is_a_clean_error(self, tmp_path: Path, ref: str) -> None:
        # A style is no name: a radio cannot be exported or deleted.
        fx, _ = _pads(tmp_path)
        with pytest.raises(ValueError, match="no album named"):
            fx.library.named(ref)


class TestManifestAndResolve:
    """``music get`` manifest + per-part resolution (catalog id, bare part name)."""

    async def test_manifest_lists_parts_with_bytes(self, tmp_path: Path) -> None:
        fx, _ = _pads(tmp_path)
        contents = await AlbumExportReader(fx.library).export(_PADS)
        assert contents.name.endswith(_PADS.value)
        assert [p.name for p in contents.parts] == ["001.mp3"]
        assert contents.parts[0].byte_count > 0

    async def test_unknown_album_id_is_a_clean_error(self, tmp_path: Path) -> None:
        fx = _fx(tmp_path)
        with pytest.raises(ValueError, match="no album named"):
            await AlbumExportReader(fx.library).export(AlbumId("abcdef"))

    def test_part_file_contains_within_album(self, tmp_path: Path) -> None:
        fx, folder = _pads(tmp_path)
        resolved = ContainmentRoot.part_file(fx.library.locate_part(_PADS, "001.mp3"))
        assert resolved == folder / "001.mp3"
        assert resolved.read_bytes()  # a real regular file, streamable

    def test_part_file_of_a_linked_part_is_its_target(self, tmp_path: Path) -> None:
        """A track the user linked into the album is the file it points at."""
        fx, folder = _pads(tmp_path)
        target = tmp_path / "elsewhere.mp3"
        target.write_bytes(b"x" * 4096)
        (folder / "link.mp3").symlink_to(target)
        location = fx.library.locate_part(_PADS, "link.mp3")
        assert ContainmentRoot.part_file(location) == target

    def test_part_file_missing_is_a_clean_error(self, tmp_path: Path) -> None:
        """A well-formed but absent part is the clean not-found, not a probe."""
        fx, _ = _pads(tmp_path)
        with pytest.raises(ValueError, match="no part name"):
            ContainmentRoot.part_file(fx.library.locate_part(_PADS, "999.mp3"))

    @pytest.mark.parametrize("hostile", _HOSTILE_PARTS)
    def test_part_file_rejects_hostile_names(
        self, tmp_path: Path, hostile: str
    ) -> None:
        """A part-name escape is refused inside the resolved album dir (F2)."""
        fx, _ = _pads(tmp_path)
        with pytest.raises(ValueError):
            ContainmentRoot.part_file(fx.library.locate_part(_PADS, hostile))

    def test_locate_part_names_the_album_dir_and_the_untrusted_name(
        self, tmp_path: Path
    ) -> None:
        """The library names where a part lives; it does not check the name."""
        fx, folder = _pads(tmp_path)
        location = fx.library.locate_part(_PADS, "../escape")
        assert location == PartLocation(folder, "../escape")
        assert fx.library.album_dir(fx.library.album(_PADS)) == folder

    def test_part_file_unknown_album_rejected(self, tmp_path: Path) -> None:
        """An id with no catalog entry is a clean error, never a filesystem probe."""
        fx = _fx(tmp_path)
        with pytest.raises(ValueError, match="no album named"):
            ContainmentRoot.part_file(
                fx.library.locate_part(AlbumId("abcdef"), "001.mp3")
            )


class TestRemove:
    """``music_remove`` deletes an idle album and forgets it."""

    def test_remove_deletes_idle_album(self, tmp_path: Path) -> None:
        fx, folder = _pads(tmp_path)
        fx.library.remove(_PADS)
        assert fx.service.catalog.by_id(_PADS) is None
        assert not folder.exists()

    async def test_the_playing_album_stays_catalogued(self, tmp_path: Path) -> None:
        """F5: after another album is removed, every live Part is still catalogued."""
        idle = seed_album(tmp_path / "programs", 1, name="idle", album_id="bbbbbb")
        fx, _ = _pads(tmp_path)
        fx.service.replay_album(_PADS)
        await fx.service.run_once()

        fx.library.remove(AlbumId("bbbbbb"))

        assert fx.service.catalog.by_id(_PADS) is not None
        assert fx.service.catalog.by_id(AlbumId("bbbbbb")) is None
        assert not (fx.root / idle).exists()

    def test_remove_unknown_album_rejected(self, tmp_path: Path) -> None:
        fx = _fx(tmp_path)
        with pytest.raises(ValueError, match="no album named"):
            fx.library.remove(AlbumId("abcdef"))

    def test_remove_forgets_entry_when_directory_already_gone(
        self, tmp_path: Path
    ) -> None:
        # A catalogued album whose on-disk directory has already vanished must not
        # leave a ghost id: remove forgets the catalog entry cleanly rather than
        # raising on the missing directory and failing every retry until a rescan.
        fx, folder = _pads(tmp_path)
        shutil.rmtree(folder)  # the directory disappears out from under it

        fx.library.remove(_PADS)

        assert fx.service.catalog.by_id(_PADS) is None  # no ghost id
        # A second remove sees no entry -- the clean not-found, not a repeat failure.
        with pytest.raises(ValueError, match="no album named"):
            fx.library.remove(_PADS)


def _seed_hostile_manifest(root: Path, identity: str) -> None:
    """Persist an album whose manifest names a hostile Part file (as a corrupt disk)."""
    draft = ManifestDraft(
        album_id=AlbumId("cccccc"),
        tags=AlbumTags(style="techno", vibe="ambient", name="hostile"),
        fingerprint=PromptFingerprint("deadbeef"),
        parts=(
            PartEntry(index=1, file=identity, status=PartStatus.READY, duration_ms=1),
        ),
    )
    FilesystemProgramStore(root).create(draft)


class TestManifestContainment:
    """``manifest`` refuses a hostile on-disk Part identity rather than stat outside."""

    @pytest.mark.parametrize("identity", _HOSTILE_IDENTITIES)
    async def test_manifest_rejects_hostile_part_identity(
        self, tmp_path: Path, identity: str
    ) -> None:
        _seed_hostile_manifest(tmp_path / "programs", identity)
        fx = _fx(tmp_path)  # scans the seeded album into the shared catalog
        with pytest.raises(ValueError):
            await AlbumExportReader(fx.library).export(AlbumId("cccccc"))
