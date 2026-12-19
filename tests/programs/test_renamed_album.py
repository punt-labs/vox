"""A sync that renames, adds or removes album folders under a running daemon.

The album id at the end of a ``<slug>-<id>`` folder name is the album's stable
identity. These tests drive the daemon's own wiring (:class:`ProgramSubsystem`)
over a real programs root, change the folders the way a file sync does, and
then list and play with no restart.
"""

from __future__ import annotations

import logging
import shutil
from typing import TYPE_CHECKING, Self, final
from unittest.mock import AsyncMock, MagicMock

import pytest

from punt_vox.voxd.daemon_settings import DaemonSettings
from punt_vox.voxd.programs.active_context import ActiveSelection
from punt_vox.voxd.programs.album_id import AlbumId
from punt_vox.voxd.programs.catalog import Catalog
from punt_vox.voxd.programs.catalog_rescan import CatalogRescan
from punt_vox.voxd.programs.change_signal import ChangeSignal
from punt_vox.voxd.programs.filesystem_store import FilesystemProgramStore
from punt_vox.voxd.programs.mpv.mpv_engine import MpvEngine
from punt_vox.voxd.programs.part_location import PartLocation
from punt_vox.voxd.programs.rotate_policy import RotatePolicy
from punt_vox.voxd.programs.selection import Selection
from punt_vox.voxd.programs.selection_playback import SelectionPlayback
from punt_vox.voxd.programs.store_errors import AlbumNotFoundError
from punt_vox.voxd.programs.wiring import ProgramSubsystem

from .conftest import QuietProducer, seed_album

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.voxd.programs.catalog import Album
    from punt_vox.voxd.programs.types import AlbumListRow


def _subsystem(root: Path) -> ProgramSubsystem:
    """Build the daemon's subsystem over ``root``; mpv is never started."""
    return ProgramSubsystem(
        root, QuietProducer(), MpvEngine.production(root / "mpv.sock"), DaemonSettings
    )


async def _list(subsystem: ProgramSubsystem) -> list[AlbumListRow]:
    """Return the rows ``program_list`` replies with."""
    ws = MagicMock()
    ws.send_json = AsyncMock()
    await subsystem.handlers()["program_list"]({"id": "l1"}, ws)
    rows: list[AlbumListRow] = ws.send_json.await_args.args[0]["programs"]
    return rows


class TestRenamedFolder:
    """A folder renamed with its ``-<id>`` suffix kept is the same album."""

    async def test_list_reads_the_album_at_its_new_folder(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a3f1c9")
        subsystem = _subsystem(root)
        (root / old).rename(root / "night-drive-a3f1c9")

        rows = await _list(subsystem)

        assert [(r["id"], r["ready"], r["error"]) for r in rows] == [
            ("a3f1c9", 2, None)
        ]

    async def test_play_by_id_plays_from_the_new_folder(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a3f1c9")
        subsystem = _subsystem(root)
        (root / old).rename(root / "night-drive-a3f1c9")
        service = subsystem.service

        service.replay_album(AlbumId("a3f1c9"))
        await service.run_once()

        assert service.active_backing_locators() == {"night-drive-a3f1c9"}


class TestRenamedWhilePlaying:
    """Music playing when a sync renames its folder plays on from the new folder."""

    def test_the_track_after_the_rename_plays_from_the_new_folder(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a3f1c9")
        (album,) = FilesystemProgramStore(root).scan()
        selection = Selection.live([album])
        playback = SelectionPlayback(selection, RotatePolicy())
        active = ActiveSelection(root, selection, "radio")
        (root / old).rename(root / "night-drive-a3f1c9")

        playback.rotate()  # the playing track ended
        playing = playback.playing

        assert playing is not None
        assert active.locate(playing).album_dir == root / "night-drive-a3f1c9"

    async def test_removing_the_playing_album_is_refused(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a3f1c9")
        subsystem = _subsystem(root)
        subsystem.service.replay_album(AlbumId("a3f1c9"))
        await subsystem.service.run_once()
        (root / old).rename(root / "night-drive-a3f1c9")
        ws = MagicMock()
        ws.send_json = AsyncMock()

        await subsystem.handlers()["music_remove"]({"id": "r1", "album": "a3f1c9"}, ws)

        reply: dict[str, object] = ws.send_json.await_args.args[0]
        assert (reply["type"], (root / "night-drive-a3f1c9").is_dir()) == (
            "error",
            True,
        )

    def test_a_track_is_located_in_the_new_folder(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a3f1c9")
        (album,) = FilesystemProgramStore(root).scan()
        selection = Selection.live([album])
        active = ActiveSelection(root, selection, "radio")
        (root / old).rename(root / "night-drive-a3f1c9")

        located = [active.locate(part) for part in selection.playable_pool()]

        assert located[-1:] == [PartLocation(root / "night-drive-a3f1c9", "002.mp3")]

    def test_an_album_whose_folder_is_gone_reads_as_missing(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, album_id="a3f1c9")
        (album,) = FilesystemProgramStore(root).scan()
        shutil.rmtree(root / old)

        with pytest.raises(AlbumNotFoundError):
            album.ready_parts()

    def test_a_folder_named_for_the_id_holding_another_album_is_not_followed(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, album_id="a3f1c9")
        (album,) = FilesystemProgramStore(root).scan()
        shutil.rmtree(root / old)
        other = seed_album(root, 1, style="dub", album_id="7b2e04")
        (root / other).rename(root / "dub-a3f1c9")

        with pytest.raises(AlbumNotFoundError, match="no saved album a3f1c9"):
            album.ready_parts()


class TestAddedFolder:
    """A folder a sync adds is listed and playable with no restart."""

    async def test_list_and_play_an_album_added_after_start(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, style="trance", vibe="calm", album_id="a3f1c9")
        subsystem = _subsystem(root)
        added = seed_album(root, 1, 2, 3, style="dub", vibe="warm", album_id="7b2e04")
        service = subsystem.service

        listed = {r["id"]: r["ready"] for r in await _list(subsystem)}
        service.replay_album(AlbumId("7b2e04"))
        await service.run_once()

        assert (listed, service.active_backing_locators()) == (
            {"a3f1c9": 1, "7b2e04": 3},
            frozenset({added}),
        )


class TestRemovedFolder:
    """A folder a sync removes leaves the list without an error per album."""

    async def test_list_drops_the_removed_album(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, style="trance", vibe="calm", album_id="a3f1c9")
        gone = seed_album(root, 1, style="dub", vibe="warm", album_id="7b2e04")
        subsystem = _subsystem(root)
        shutil.rmtree(root / gone)

        rows = await _list(subsystem)

        assert [(r["id"], r["error"]) for r in rows] == [("a3f1c9", None)]

    async def test_removal_logs_no_error(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        root = tmp_path / "programs"
        gone = seed_album(root, 1, style="dub", vibe="warm", album_id="7b2e04")
        subsystem = _subsystem(root)
        shutil.rmtree(root / gone)

        with caplog.at_level(logging.WARNING):
            await _list(subsystem)

        assert [r.getMessage() for r in caplog.records] == []

    def test_play_by_id_of_a_removed_album_says_no_such_album(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        gone = seed_album(root, 1, style="dub", vibe="warm", album_id="7b2e04")
        subsystem = _subsystem(root)
        shutil.rmtree(root / gone)

        with pytest.raises(ValueError, match=r"^no album with id '7b2e04'$"):
            subsystem.service.replay_album(AlbumId("7b2e04"))


class TestFolderNames:
    """The store lists the folders under the root without reading a manifest."""

    def test_a_missing_root_has_no_folders(self, tmp_path: Path) -> None:
        assert FilesystemProgramStore(tmp_path / "absent").folder_names() == set()

    def test_lists_folders_and_not_files(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        locator = seed_album(root, 1, album_id="a3f1c9")
        (root / "notes.txt").write_text("not an album")
        assert FilesystemProgramStore(root).folder_names() == {locator}


@final
class _UnlistableFolders:
    """Album folders whose root cannot be listed."""

    __slots__ = ()

    def folder_names(self) -> frozenset[str]:
        raise PermissionError(13, "Permission denied")

    def scan(self) -> tuple[Album, ...]:
        raise AssertionError("a failed listing must not scan")


class TestCatalogRescan:
    """The rescan rules: when it scans, and what it keeps."""

    def test_unchanged_folders_keep_the_same_index(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, album_id="a3f1c9")
        store = FilesystemProgramStore(root)
        index = {album.id: album for album in store.scan()}

        assert CatalogRescan(store, store.folder_names()).reconciled(index) is index

    def test_an_unmoved_album_stays_the_same_object(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, album_id="a3f1c9")
        store = FilesystemProgramStore(root)
        rescan = CatalogRescan(store, store.folder_names())
        index = {album.id: album for album in store.scan()}
        seed_album(root, 1, style="dub", album_id="7b2e04")

        reconciled = rescan.reconciled(index)

        assert reconciled[AlbumId("a3f1c9")] is index[AlbumId("a3f1c9")]

    def test_a_moved_album_stays_the_same_object(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, album_id="a3f1c9")
        store = FilesystemProgramStore(root)
        rescan = CatalogRescan(store, store.folder_names())
        (known,) = store.scan()
        (root / old).rename(root / "night-drive-a3f1c9")

        moved = rescan.reconciled({known.id: known})[known.id]

        assert (moved is known, known.locator) == (True, "night-drive-a3f1c9")

    def test_an_album_whose_manifest_is_mid_write_is_kept(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        torn = seed_album(root, 1, album_id="a3f1c9")
        store = FilesystemProgramStore(root)
        rescan = CatalogRescan(store, store.folder_names())
        index = {album.id: album for album in store.scan()}
        (root / torn / "manifest.json").write_text("{")
        seed_album(root, 1, style="dub", album_id="7b2e04")

        reconciled = rescan.reconciled(index)

        assert set(reconciled) == {AlbumId("a3f1c9"), AlbumId("7b2e04")}

    def test_an_unlistable_root_keeps_the_index(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, album_id="a3f1c9")
        index = {album.id: album for album in FilesystemProgramStore(root).scan()}
        rescan = CatalogRescan(_UnlistableFolders(), frozenset())

        with caplog.at_level(logging.WARNING):
            reconciled = rescan.reconciled(index)

        assert (reconciled is index, [r.getMessage() for r in caplog.records]) == (
            True,
            ["cannot rescan the album folders: [Errno 13] Permission denied"],
        )

    def test_a_rescan_that_changes_the_catalog_fires_its_signal(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        store = FilesystemProgramStore(root)
        catalog = Catalog(store.scan())
        catalog.follow(store)
        signal = ChangeSignal()
        heard: list[str] = []
        signal.subscribe(_Heard(heard))
        catalog.attach_change_signal(signal)
        seed_album(root, 1, album_id="a3f1c9")

        catalog.by_id(AlbumId("a3f1c9"))
        catalog.by_id(AlbumId("a3f1c9"))

        assert heard == ["changed"]


@final
class _Heard:
    """A change listener that writes down each notification."""

    __slots__ = ("_heard",)
    _heard: list[str]

    def __new__(cls, heard: list[str]) -> Self:
        self = super().__new__(cls)
        self._heard = heard
        return self

    def notify_changed(self) -> None:
        self._heard.append("changed")
