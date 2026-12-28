"""A sync that renames, adds or removes album folders under a running daemon.

The album id at the end of a ``<slug>-<id>`` folder name is the album's stable
identity. These tests drive the daemon's own wiring (:class:`ProgramSubsystem`)
over a real programs root, change the folders the way a file sync does, and
then list and play with no restart.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Self, cast, final
from unittest.mock import AsyncMock, MagicMock

import pytest

from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.programs.active_context import ActiveSelection
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_list_reader import AlbumListReader
from punt_vox.daemon.programs.catalog import Album, Catalog
from punt_vox.daemon.programs.catalog_rescan import CatalogRescan
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.part_location import PartLocation
from punt_vox.daemon.programs.rotate_policy import RotatePolicy
from punt_vox.daemon.programs.selection import Selection
from punt_vox.daemon.programs.selection_playback import SelectionPlayback
from punt_vox.daemon.programs.selection_shelf import AlbumShelf
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError
from punt_vox.daemon.programs.wiring import ProgramSubsystem

from .conftest import (
    InMemoryPartStore,
    InMemoryProgramStore,
    QuietProducer,
    locator_of,
    make_manifest,
    seed_album,
)
from .creation_fakes import GatedProducer

if TYPE_CHECKING:
    from collections.abc import Iterator
    from threading import Event

    from punt_vox.daemon.programs.album_manifest import AlbumManifest, ManifestDraft
    from punt_vox.daemon.programs.types import AlbumListRow, ListRead


def _subsystem(
    root: Path, producer: QuietProducer | GatedProducer | None = None
) -> ProgramSubsystem:
    """Build the daemon's subsystem over ``root``; mpv is never started."""
    return ProgramSubsystem(
        root,
        producer or QuietProducer(),
        MpvEngine.production(root / "mpv.sock"),
        DaemonSettings,
    )


async def _send(
    subsystem: ProgramSubsystem, kind: str, msg: dict[str, object]
) -> dict[str, object]:
    """Send one wire message to the subsystem and return its last reply."""
    ws = MagicMock()
    ws.send_json = AsyncMock()
    await subsystem.handlers()[kind]({"id": "m1", **msg}, ws)
    reply: dict[str, object] = ws.send_json.await_args.args[0]
    return reply


def _folders(root: Path) -> list[str]:
    """Return the folders under ``root``, sorted."""
    return sorted(path.name for path in root.iterdir() if path.is_dir())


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


class TestRenamedOnAnotherMachine:
    """An album renamed elsewhere syncs in under its new folder and new name."""

    @staticmethod
    async def _synced(tmp_path: Path) -> ProgramSubsystem:
        """Return a subsystem that saw ``dawn``, then the sync of its rename."""
        root = tmp_path / "programs"
        old = seed_album(root, 1, name="dawn", album_id="a3f1c9")
        subsystem = _subsystem(root)
        await _list(subsystem)
        staging = tmp_path / "elsewhere"
        new = seed_album(staging, 1, name="night-drive", album_id="a3f1c9")
        shutil.rmtree(root / old)
        shutil.copytree(staging / new, root / new)
        return subsystem

    async def test_list_shows_the_new_name(self, tmp_path: Path) -> None:
        subsystem = await self._synced(tmp_path)

        rows = await _list(subsystem)

        assert [(r["id"], r["name"]) for r in rows] == [("a3f1c9", "night-drive")]

    async def test_play_by_the_new_name_finds_it(self, tmp_path: Path) -> None:
        subsystem = await self._synced(tmp_path)

        album = subsystem.service.catalog.by_name("night-drive")

        assert album is not None
        assert album.id == AlbumId("a3f1c9")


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


class TestManifestStamps:
    """The store lists the folders under the root without reading a manifest."""

    def test_a_missing_root_has_no_folders(self, tmp_path: Path) -> None:
        assert FilesystemProgramStore(tmp_path / "absent").manifest_stamps() == {}

    def test_lists_folders_and_not_files(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        locator = seed_album(root, 1, album_id="a3f1c9")
        (root / "notes.txt").write_text("not an album")
        assert set(FilesystemProgramStore(root).manifest_stamps()) == {locator}

    def test_a_folder_with_no_manifest_has_no_stamp(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        (root / ".stfolder").mkdir(parents=True)
        assert FilesystemProgramStore(root).manifest_stamps() == {".stfolder": None}

    def test_a_rewritten_manifest_changes_its_stamp(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        locator = seed_album(root, 1, album_id="a3f1c9")
        store = FilesystemProgramStore(root)
        before = store.manifest_stamps()
        manifest = root / locator / "manifest.json"
        manifest.write_text(manifest.read_text() + " ")
        assert store.manifest_stamps() != before


@final
class _UnlistableFolders:
    """Album folders whose root cannot be listed."""

    __slots__ = ()

    def manifest_stamps(self) -> dict[str, tuple[int, int, int] | None]:
        raise PermissionError(13, "Permission denied")

    def scan(self) -> tuple[Album, ...]:
        raise AssertionError("a failed listing must not scan")


@final
class _FaultyFolders:
    """Album folders whose listing, then whose scan, fails until told to heal."""

    __slots__ = ("_inner", "listing_fails", "scan_fails")
    _inner: FilesystemProgramStore
    listing_fails: bool
    scan_fails: bool

    def __new__(cls, inner: FilesystemProgramStore) -> Self:
        self = super().__new__(cls)
        self._inner = inner
        self.listing_fails = True
        self.scan_fails = True
        return self

    def manifest_stamps(self) -> dict[str, tuple[int, int, int] | None]:
        if self.listing_fails:
            raise PermissionError(13, "Permission denied")
        return self._inner.manifest_stamps()

    def scan(self) -> tuple[Album, ...]:
        if self.scan_fails:
            raise OSError(5, "Input/output error")
        return self._inner.scan()


class TestCatalogRescan:
    """The rescan rules: when it scans, and what it keeps."""

    def test_unchanged_folders_keep_the_same_index(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, album_id="a3f1c9")
        store = FilesystemProgramStore(root)
        index = {album.id: album for album in store.scan()}

        assert CatalogRescan(store).reconciled(index, frozenset()) is index

    def test_an_unmoved_album_stays_the_same_object(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, album_id="a3f1c9")
        store = FilesystemProgramStore(root)
        rescan = CatalogRescan(store)
        index = {album.id: album for album in store.scan()}
        seed_album(root, 1, style="dub", album_id="7b2e04")

        reconciled = rescan.reconciled(index, frozenset())

        assert reconciled[AlbumId("a3f1c9")] is index[AlbumId("a3f1c9")]

    def test_a_moved_album_stays_the_same_object(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, album_id="a3f1c9")
        store = FilesystemProgramStore(root)
        rescan = CatalogRescan(store)
        (known,) = store.scan()
        (root / old).rename(root / "night-drive-a3f1c9")

        moved = rescan.reconciled({known.id: known}, frozenset())[known.id]

        assert (moved is known, known.locator) == (True, "night-drive-a3f1c9")

    def test_an_album_whose_manifest_is_mid_write_is_kept(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        torn = seed_album(root, 1, album_id="a3f1c9")
        store = FilesystemProgramStore(root)
        rescan = CatalogRescan(store)
        index = {album.id: album for album in store.scan()}
        (root / torn / "manifest.json").write_text("{")
        seed_album(root, 1, style="dub", album_id="7b2e04")

        reconciled = rescan.reconciled(index, frozenset())

        assert set(reconciled) == {AlbumId("a3f1c9"), AlbumId("7b2e04")}

    def test_an_unlistable_root_keeps_the_index(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, album_id="a3f1c9")
        index = {album.id: album for album in FilesystemProgramStore(root).scan()}
        rescan = CatalogRescan(_UnlistableFolders())

        with caplog.at_level(logging.WARNING):
            reconciled = rescan.reconciled(index, frozenset())

        assert (reconciled is index, [r.getMessage() for r in caplog.records]) == (
            True,
            ["cannot rescan the album folders: [Errno 13] Permission denied"],
        )

    def test_a_fault_ends_only_when_the_scan_succeeds(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, album_id="a3f1c9")
        folders = _FaultyFolders(FilesystemProgramStore(root))
        rescan = CatalogRescan(folders)
        logger = "punt_vox.daemon.programs.catalog_rescan"

        with caplog.at_level(logging.INFO, logger=logger):
            rescan.reconciled({}, frozenset())  # the listing fails
            folders.listing_fails = False
            rescan.reconciled({}, frozenset())  # the listing works, the scan fails
            rescan.reconciled({}, frozenset())
            folders.scan_fails = False
            rescan.reconciled({}, frozenset())  # both work

        assert [r.levelname for r in caplog.records if r.name == logger] == [
            "WARNING",
            "INFO",
        ]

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


_PROMPTS: dict[str, object] = {
    "base_prompt": "warm pads",
    "variations": [f"variation {i}" for i in range(1, 13)],
}


class TestSyncInProgress:
    """A sync caught half way is listed once it finishes, with no restart."""

    async def test_a_folder_synced_before_its_manifest_is_listed_when_it_lands(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, style="trance", vibe="calm", album_id="a3f1c9")
        made = seed_album(tmp_path / "staging", 1, style="dub", album_id="7b2e04")
        subsystem = _subsystem(root)
        (root / made).mkdir()  # the sync creates the folder first
        before = [r["id"] for r in await _list(subsystem)]
        for path in (tmp_path / "staging" / made).iterdir():  # then the files
            shutil.copy2(path, root / made / path.name)

        after = [r["id"] for r in await _list(subsystem)]

        assert (before, sorted(after)) == (["a3f1c9"], ["7b2e04", "a3f1c9"])

    async def test_a_new_album_caught_with_a_torn_manifest_is_listed_once_whole(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, style="trance", vibe="calm", album_id="a3f1c9")
        subsystem = _subsystem(root)
        made = seed_album(root, 1, style="dub", album_id="7b2e04")
        whole = (root / made / "manifest.json").read_text()
        (root / made / "manifest.json").write_text('{"id": "7b2e04", ')
        await _list(subsystem)
        (root / made / "manifest.json").write_text(whole)

        after = [r["id"] for r in await _list(subsystem)]

        assert sorted(after) == ["7b2e04", "a3f1c9"]

    async def test_an_album_renamed_with_a_torn_manifest_stays_listed(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a3f1c9")
        subsystem = _subsystem(root)
        whole = (root / old / "manifest.json").read_text()
        (root / old).rename(root / "night-a3f1c9")
        (root / "night-a3f1c9" / "manifest.json").write_text(whole[:10])
        torn = [(r["id"], r["error"] is not None) for r in await _list(subsystem)]
        (root / "night-a3f1c9" / "manifest.json").write_text(whole)

        healed = [(r["id"], r["ready"], r["error"]) for r in await _list(subsystem)]

        assert (torn, healed) == ([("a3f1c9", True)], [("a3f1c9", 2, None)])

    async def test_a_folder_with_no_manifest_rescans_once_not_every_query(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, album_id="a3f1c9")
        subsystem = _subsystem(root)
        await _list(subsystem)
        scans: list[str] = []
        original = FilesystemProgramStore.scan

        def counted(store: FilesystemProgramStore) -> tuple[Album, ...]:
            scans.append("scan")
            return original(store)

        monkeypatch.setattr(FilesystemProgramStore, "scan", counted)
        (root / ".stfolder").mkdir()  # a Syncthing marker, never an album

        for _ in range(3):
            await _list(subsystem)

        assert scans == ["scan"]


class TestListDuringRename:
    """A rename that lands while a listing reads off the loop."""

    async def test_the_album_is_listed_from_its_new_folder(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a3f1c9")
        subsystem = _subsystem(root)
        original = AlbumListReader._read_snapshot

        def renaming(albums: tuple[Album, ...], stop: Event) -> list[ListRead]:
            (root / old).rename(root / "night-drive-a3f1c9")
            return original(albums, stop)

        monkeypatch.setattr(AlbumListReader, "_read_snapshot", staticmethod(renaming))

        reply = await _send(subsystem, "program_list", {})

        assert [(r["id"], r["ready"]) for r in _rows(reply)] == [("a3f1c9", 2)]

    async def test_a_listing_lists_the_root_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "programs"
        for album_id in ("a3f1c9", "7b2e04", "c0ffee"):
            seed_album(root, 1, style=f"s{album_id}", album_id=album_id)
        subsystem = _subsystem(root)
        await _list(subsystem)
        listings: list[Path] = []
        original = Path.iterdir

        def counted(path: Path) -> Iterator[Path]:
            if path == root:
                listings.append(path)
            return original(path)

        monkeypatch.setattr(Path, "iterdir", counted)

        await _list(subsystem)

        assert len(listings) == 1


class TestMusicNewInFlight:
    """An album ``music new`` is still making is neither listed nor removable."""

    async def test_it_is_not_listed_until_its_track_is_made(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        producer = GatedProducer()
        subsystem = _subsystem(root, producer)
        making = asyncio.create_task(
            _send(subsystem, "music_new", {"base_prompt": "pads", "name": "pads"})
        )
        while not producer.started:
            await asyncio.sleep(0)
        listed = [r["id"] for r in await _list(subsystem)]
        producer.release_all()
        await making

        assert (listed, len(await _list(subsystem))) == ([], 1)

    async def test_removing_it_is_refused(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        producer = GatedProducer()
        subsystem = _subsystem(root, producer)
        making = asyncio.create_task(
            _send(subsystem, "music_new", {"base_prompt": "pads", "name": "pads"})
        )
        while not producer.started:
            await asyncio.sleep(0)
        (folder,) = _folders(root)
        reply = await _send(subsystem, "music_remove", {"album": folder[-6:]})
        producer.release_all()
        await making

        assert (reply["type"], _folders(root)) == ("error", [folder])


class TestRemoveAfterRename:
    """``music remove`` deletes or refuses by album id, wherever its folder is."""

    async def test_an_album_a_creation_is_making_is_refused_after_a_rename(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        producer = GatedProducer()
        subsystem = _subsystem(root, producer)
        await _send(
            subsystem, "program_on", {"style": "trance", "vibe": "calm", **_PROMPTS}
        )
        (folder,) = _folders(root)
        renamed = f"renamed-{folder[-6:]}"
        (root / folder).rename(root / renamed)

        reply = await _send(subsystem, "music_remove", {"album": folder[-6:]})
        subsystem.service.creator.shutdown()
        producer.release_all()

        assert (reply["type"], _folders(root)) == ("error", [renamed])

    async def test_a_folder_renamed_as_it_is_removed_is_removed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a3f1c9")
        subsystem = _subsystem(root)
        original = FilesystemProgramStore.delete

        def renaming(store: FilesystemProgramStore, directory: str) -> None:
            if (root / old).is_dir():  # the sync lands between lookup and delete
                (root / old).rename(root / "night-drive-a3f1c9")
            original(store, directory)

        monkeypatch.setattr(FilesystemProgramStore, "delete", renaming)

        reply = await _send(subsystem, "music_remove", {"album": "a3f1c9"})

        assert (reply["type"], _folders(root)) == ("removed", [])


class TestUnlistableRoot:
    """A root that cannot be listed is logged when it starts and when it ends."""

    async def test_a_standing_fault_warns_once_and_its_end_is_noted(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, album_id="a3f1c9")
        subsystem = _subsystem(root)
        await _list(subsystem)
        logger = "punt_vox.daemon.programs.catalog_rescan"
        root.chmod(0)
        try:
            with caplog.at_level(logging.INFO, logger=logger):
                await _list(subsystem)
                await _list(subsystem)
                root.chmod(0o755)
                await _list(subsystem)
                await _list(subsystem)
        finally:
            root.chmod(0o755)

        assert [r.levelname for r in caplog.records if r.name == logger] == [
            "WARNING",
            "INFO",
        ]


class TestConflictLog:
    """Two folders holding one album id log one error naming both."""

    async def test_the_conflict_is_logged_once(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, album_id="a3f1c9")
        subsystem = _subsystem(root)
        shutil.copytree(root / old, root / "a-a3f1c9")
        (root / old).rename(root / "b-a3f1c9")

        with caplog.at_level(logging.ERROR):
            await _list(subsystem)
            seed_album(root, 1, style="dub", album_id="7b2e04")  # another rescan
            await _list(subsystem)

        named = [
            r
            for r in caplog.records
            if "a-a3f1c9" in r.getMessage() and "b-a3f1c9" in r.getMessage()
        ]
        assert len(named) == 1


@pytest.fixture
def renamed_unreadable(tmp_path: Path) -> Iterator[tuple[Album, AlbumShelf]]:
    """Yield an album and its shelf, read once, then renamed with a 000 manifest."""
    root = tmp_path / "programs"
    old = seed_album(root, 1, 2, album_id="a3f1c9")
    (album,) = FilesystemProgramStore(root).scan()
    shelf = AlbumShelf(album)
    shelf.ready_parts()
    (root / old).rename(root / "night-a3f1c9")
    manifest = root / "night-a3f1c9" / "manifest.json"
    manifest.chmod(0)
    try:
        yield album, shelf
    finally:
        manifest.chmod(0o644)


class TestRenamedWithAnUnreadableManifest:
    """A renamed folder whose manifest cannot be read is a fault, not a gone album."""

    def test_reading_the_album_raises_the_read_error(
        self, renamed_unreadable: tuple[Album, AlbumShelf]
    ) -> None:
        album, _ = renamed_unreadable
        with pytest.raises(PermissionError):
            album.ready_parts()

    def test_the_shelf_keeps_its_parts_and_reports_the_fault(
        self, renamed_unreadable: tuple[Album, AlbumShelf]
    ) -> None:
        _, shelf = renamed_unreadable

        parts = [part.index for part in shelf.ready_parts()]

        assert (parts, shelf.fault) == (
            [1, 2],
            "could not read album a3f1c9: [Errno 13] Permission denied",
        )


class TestDeleteFindsEveryFolder:
    """Deleting an album removes each folder named for its id, read or not."""

    def test_a_renamed_folder_with_a_torn_manifest_is_deleted(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, 2, album_id="a3f1c9")
        (album,) = FilesystemProgramStore(root).scan()
        (root / old).rename(root / "night-a3f1c9")
        (root / "night-a3f1c9" / "manifest.json").write_text('{"id": "a3f1c9", ')

        album.delete()

        assert _folders(root) == []

    def test_three_conflict_copies_are_all_deleted(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, album_id="a3f1c9")
        (album,) = FilesystemProgramStore(root).scan()
        for copy in ("a-a3f1c9", "b-a3f1c9"):
            shutil.copytree(root / old, root / copy)
        (root / old).rename(root / "c-a3f1c9")

        album.delete()

        assert _folders(root) == []

    @pytest.mark.parametrize(
        "copy", ["trance--calm-a3f1c9 (conflicted copy)", "night-a3f1c9.sync-conflict"]
    )
    def test_a_conflict_copy_not_named_for_the_id_is_deleted(
        self, tmp_path: Path, copy: str
    ) -> None:
        root = tmp_path / "programs"
        old = seed_album(root, 1, 1, style="trance", vibe="calm", album_id="a3f1c9")
        shutil.copytree(root / old, root / copy)
        (album,) = FilesystemProgramStore(root).scan()

        album.delete()

        assert _folders(root) == []

    def test_a_folder_named_for_the_id_holding_another_album_survives(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, style="trance", vibe="calm", album_id="a3f1c9")
        other = seed_album(root, 1, style="jazz", vibe="cool", album_id="bbbbbb")
        (root / other).rename(root / "mine-a3f1c9")
        store = FilesystemProgramStore(root)
        target = next(a for a in store.scan() if a.id == AlbumId("a3f1c9"))

        target.delete()

        assert _folders(root) == ["mine-a3f1c9"]

    def test_a_copy_that_survives_the_sweep_is_named(self) -> None:
        copy = make_manifest(1, style="jazz", album_id="a3f1c9")
        store = _StickyProgramStore(locator_of(copy))
        store.preload(make_manifest(1, album_id="a3f1c9"))
        store.preload(copy)
        album = next(a for a in store.scan() if a.locator != locator_of(copy))

        with pytest.raises(
            ValueError,
            match=rf"^album a3f1c9 is still in folder {locator_of(copy)};"
            r" remove it again$",
        ):
            album.delete()


@final
class _StickyProgramStore:
    """An in-memory store that never deletes one folder, as a stuck sync would."""

    __slots__ = ("_inner", "_sticky")
    _inner: InMemoryProgramStore
    _sticky: str

    def __new__(cls, sticky: str) -> Self:
        self = super().__new__(cls)
        self._inner = InMemoryProgramStore()
        self._sticky = sticky
        return self

    def preload(self, manifest: AlbumManifest) -> None:
        self._inner.preload(manifest)

    def scan(self) -> tuple[Album, ...]:
        return tuple(
            Album(album.manifest, album.locator, self) for album in self._inner.scan()
        )

    def manifest_stamps(self) -> dict[str, tuple[int, int, int] | None]:
        return self._inner.manifest_stamps()

    def open(self, directory: str) -> InMemoryPartStore:
        return self._inner.open(directory)

    def create(self, draft: ManifestDraft) -> InMemoryPartStore:
        return self._inner.create(draft)

    def delete(self, directory: str) -> None:
        if directory != self._sticky:
            self._inner.delete(directory)


class TestDeleteThroughAnyStore:
    """Deleting an album works through every ``ProgramStore``, not only the disk."""

    def test_delete_through_the_in_memory_store(self) -> None:
        store = InMemoryProgramStore()
        store.preload(make_manifest(1, album_id="a3f1c9"))
        (album,) = store.scan()

        album.delete()

        assert store.scan() == ()


def _rows(reply: dict[str, object]) -> list[AlbumListRow]:
    """Return the rows of a ``program_list`` reply."""
    return cast("list[AlbumListRow]", reply["programs"])
