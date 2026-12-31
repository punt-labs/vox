"""Tests for the music catalog wire handlers: export and remove.

Each handler runs against a real ``MusicLibrary`` over a ``tmp_path`` root with a
fake ``WebSocket`` capturing frames. The reused invariants are asserted at these
new ops by name: a rejection sends an error frame AND leaves a WireReply WARNING
in the log; the album id is a catalog key (a non-hex/hostile id is refused by
``AlbumId``, never resolved as a path), so no authorized op deletes outside root.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from threading import Event, Lock, get_ident
from typing import TYPE_CHECKING, cast, final

from punt_vox.daemon.programs.album_manifest_file import AlbumManifestFile
from punt_vox.daemon.programs.catalog import Catalog
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.library import MusicLibrary
from punt_vox.daemon.programs.library_handlers import (
    GetHandler,
    RemoveHandler,
)

from .conftest import seed_album

if TYPE_CHECKING:
    import os

    import pytest
    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.catalog import Album


async def _nothing_uses_it(_album: Album) -> None:
    """Release an album nothing is making or playing."""


def _remover(library: MusicLibrary) -> RemoveHandler:
    """Return a remove handler for albums nothing uses or keeps tracks for."""
    return RemoveHandler(library, _nothing_uses_it, lambda _album_id: None)


def _capturing_ws() -> tuple[WebSocket, list[dict[str, object]]]:
    """Return a fake WebSocket and the list its ``send_json`` appends to."""
    sent: list[dict[str, object]] = []

    @final
    class _WS:
        async def send_json(self, payload: dict[str, object]) -> None:
            sent.append(payload)

    return cast("WebSocket", _WS()), sent


def _library(root: Path) -> MusicLibrary:
    return MusicLibrary(Catalog(FilesystemProgramStore(root).scan()), root)


class TestGetHandler:
    async def test_sizes_tracks_off_the_daemon_loop(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "programs"
        locator = seed_album(root, 1, 2, name="pads", album_id="a3f1c9")
        library = _library(root)
        ws, sent = _capturing_ws()
        track_reads: list[tuple[str, int]] = []
        loop_thread = get_ident()
        lstat = Path.lstat

        def track_lstat(path: Path) -> os.stat_result:
            if path.parent == root / locator and path.suffix == ".mp3":
                track_reads.append((path.name, get_ident()))
            return lstat(path)

        monkeypatch.setattr(Path, "lstat", track_lstat)
        await GetHandler(library)({"id": "m1", "program": "a3f1c9"}, ws)

        assert sent[-1]["parts"] == [
            {"part": "001.mp3", "bytes": 5},
            {"part": "002.mp3", "bytes": 5},
        ]
        assert [name for name, _ in track_reads] == ["001.mp3", "002.mp3"]
        assert all(thread != loop_thread for _, thread in track_reads), track_reads

    async def test_concurrent_removal_is_a_rejection_not_a_fault(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1)
        library = _library(root)
        ws, sent = _capturing_ws()
        reading = asyncio.Event()
        removed = Event()
        loop = asyncio.get_running_loop()
        read_saved = AlbumManifestFile.read_saved
        first_read = Lock()

        def delayed_read(file: AlbumManifestFile) -> str:
            # Hold only the manifest handler's read: the removal reads each
            # folder's manifest to find every copy of the album.
            if not first_read.acquire(blocking=False):
                return read_saved(file)
            loop.call_soon_threadsafe(reading.set)
            if not removed.wait(timeout=5):
                raise TimeoutError("album removal did not finish")
            return read_saved(file)

        monkeypatch.setattr(AlbumManifestFile, "read_saved", delayed_read)
        msg: dict[str, object] = {"id": "m1", "program": "a3f1c9"}
        remove_ws, remove_sent = _capturing_ws()
        with caplog.at_level(logging.WARNING):
            async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
                tasks.create_task(GetHandler(library)(msg, ws))
                try:
                    await reading.wait()
                    await _remover(library)(msg, remove_ws)
                finally:
                    removed.set()

        assert remove_sent[-1]["type"] == "removed"
        assert sent[-1]["type"] == "error"
        assert sent[-1]["message"] == "no album named 'a3f1c9'"
        assert any("rejected op" in r.getMessage() for r in caplog.records)
        assert not any("operation failed" in r.getMessage() for r in caplog.records)

    def test_success_lists_parts(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, 2, name="pads", album_id="a3f1c9")
        library = _library(root)
        ws, sent = _capturing_ws()
        msg: dict[str, object] = {"id": "m1", "program": "a3f1c9"}
        asyncio.run(GetHandler(library)(msg, ws))

        reply = sent[-1]
        assert reply["type"] == "manifest"
        assert reply["album_id"] == "a3f1c9"
        assert str(reply["album"]).endswith("a3f1c9")
        parts = reply["parts"]
        assert isinstance(parts, list)
        assert {str(p["part"]) for p in parts} == {"001.mp3", "002.mp3"}
        assert reply["missing"] == []

    def test_a_name_finds_the_album(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, name="pads", album_id="a3f1c9")
        ws, sent = _capturing_ws()
        msg: dict[str, object] = {"id": "m1", "program": "pads"}
        asyncio.run(GetHandler(_library(tmp_path))(msg, ws))
        assert (sent[-1]["type"], sent[-1]["album_id"]) == ("manifest", "a3f1c9")

    def test_a_deleted_part_is_listed_missing_not_a_fault(self, tmp_path: Path) -> None:
        """One track file deleted out of band still yields the surviving parts."""
        root = tmp_path / "programs"
        locator = seed_album(root, 1, 2, name="pads", album_id="a3f1c9")
        library = _library(root)
        (root / locator / "002.mp3").unlink()
        ws, sent = _capturing_ws()
        msg: dict[str, object] = {"id": "m1", "program": "a3f1c9"}
        asyncio.run(GetHandler(library)(msg, ws))

        reply = sent[-1]
        assert reply["type"] == "manifest"
        assert reply["parts"] == [{"part": "001.mp3", "bytes": 5}]
        assert reply["missing"] == [{"part": "002.mp3"}]

    def test_unknown_album_id_audited(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        library = _library(tmp_path / "programs")
        ws, sent = _capturing_ws()
        msg: dict[str, object] = {"id": "m2", "program": "abcdef"}
        with caplog.at_level(logging.WARNING):
            asyncio.run(GetHandler(library)(msg, ws))

        assert sent[-1]["type"] == "error"
        assert "no album named" in str(sent[-1]["message"])
        # A not-found album id is a client rejection (ValueError), not a fault.
        assert any(
            "rejected op" in r.getMessage() and "m2" in r.getMessage()
            for r in caplog.records
        )
        assert not any("operation failed" in r.getMessage() for r in caplog.records)


class TestRemoveHandler:
    def test_removes_idle_album(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        locator = seed_album(root, 1, name="idle", album_id="a3f1c9")
        library = _library(root)
        ws, sent = _capturing_ws()
        msg: dict[str, object] = {
            "type": "program_remove",
            "id": "r1",
            "program": "a3f1c9",
        }
        asyncio.run(_remover(library)(msg, ws))

        assert sent[-1] == {"type": "removed", "id": "r1", "album_id": "a3f1c9"}
        assert not (root / locator).exists()

    def test_a_name_removes_the_album_and_the_reply_has_its_id(
        self, tmp_path: Path
    ) -> None:
        locator = seed_album(tmp_path, 1, name="idle", album_id="a3f1c9")
        ws, sent = _capturing_ws()
        msg: dict[str, object] = {"id": "r1", "program": "idle"}
        asyncio.run(_remover(_library(tmp_path))(msg, ws))
        assert sent[-1] == {"type": "removed", "id": "r1", "album_id": "a3f1c9"}
        assert not (tmp_path / locator).exists()

    def test_token_does_not_grant_fs_delete(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A hostile album ref is a bad catalog key, never a path -- nothing deleted."""
        root = tmp_path / "programs"
        outside = tmp_path / "victim.txt"
        outside.write_text("keep me")
        library = _library(root)
        ws, sent = _capturing_ws()
        for hostile in ("../../victim", "/etc/passwd", "a/b"):
            msg: dict[str, object] = {"type": "program_remove", "program": hostile}
            with caplog.at_level(logging.WARNING):
                asyncio.run(_remover(library)(msg, ws))
            assert sent[-1]["type"] == "error"
        assert outside.read_text() == "keep me"


class TestLibraryFaultClassification:
    """A LookupError/OSError from the library audits as a fault, not a rejection.

    The handlers split ``_LIBRARY_FAILURES`` via ``WireReply.reject_or_fault``: a
    deleted album dir (``LookupError``) or a filesystem fault (``OSError``) is a
    server-side operational failure, distinct from the ``ValueError`` rejections
    the other tests cover. Both still reply a clean id-stamped error frame rather
    than escaping to the router teardown.
    """

    def test_lookup_error_is_an_operational_fault(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        seed_album(tmp_path, 1, album_id="a3f1c9")
        library = _library(tmp_path)

        def vanished(_self: MusicLibrary, _album_id: object) -> object:
            raise LookupError("album dir vanished mid-op")

        monkeypatch.setattr(MusicLibrary, "album", vanished)
        ws, sent = _capturing_ws()
        msg: dict[str, object] = {"id": "m9", "program": "a3f1c9"}
        with caplog.at_level(logging.WARNING, logger="punt_vox.daemon.wire_reply"):
            asyncio.run(GetHandler(library)(msg, ws))
        assert sent[-1]["type"] == "error"
        assert any(
            r.levelno == logging.ERROR and "operation failed" in r.getMessage()
            for r in caplog.records
        )
        assert not any("rejected op" in r.getMessage() for r in caplog.records)

    def test_corrupt_manifest_get_is_an_operational_fault(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A ``music get`` on an album whose on-disk manifest turned corrupt faults.

        The album is healthy when the catalog scans it, then its manifest is
        overwritten with non-UTF-8 bytes -- store corruption. ``program_get``
        re-reads it live, so the manifest reader raises ``OSError`` (not the
        ``ValueError`` a client rejection uses) and the handler audits it as an
        operational fault while still returning a clean id-stamped error frame.
        """
        root = tmp_path / "programs"
        locator = seed_album(root, 1, name="idle", album_id="a3f1c9")
        library = _library(root)  # the catalog scans the still-healthy album
        (root / locator / "manifest.json").write_bytes(b"\xff\xfe not utf-8")
        ws, sent = _capturing_ws()
        msg: dict[str, object] = {"id": "m8", "program": "a3f1c9"}
        with caplog.at_level(logging.WARNING, logger="punt_vox.daemon.wire_reply"):
            asyncio.run(GetHandler(library)(msg, ws))
        assert sent[-1]["type"] == "error"
        assert sent[-1]["id"] == "m8"  # a clean, id-stamped frame, not a torn socket
        assert any(
            r.levelno == logging.ERROR and "operation failed" in r.getMessage()
            for r in caplog.records
        )
        assert not any("rejected op" in r.getMessage() for r in caplog.records)

    def test_os_error_is_an_operational_fault(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, name="idle", album_id="a3f1c9")
        library = _library(root)

        def disk_fault(_self: MusicLibrary, _album_id: object) -> object:
            raise OSError("disk failure removing album")

        monkeypatch.setattr(MusicLibrary, "remove", disk_fault)
        ws, sent = _capturing_ws()
        msg: dict[str, object] = {
            "type": "program_remove",
            "id": "r9",
            "program": "a3f1c9",
        }
        with caplog.at_level(logging.WARNING, logger="punt_vox.daemon.wire_reply"):
            asyncio.run(_remover(library)(msg, ws))
        assert sent[-1]["type"] == "error"
        assert any(
            r.levelno == logging.ERROR and "operation failed" in r.getMessage()
            for r in caplog.records
        )
        assert not any("rejected op" in r.getMessage() for r in caplog.records)
