"""Folders indexed while a daemon runs, as its clients see them."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import pytest
from _waiting import until
from programs.conftest import QuietProducer
from remove_album.daemon import running

from punt_vox.daemon.programs import album_indexer
from punt_vox.daemon.programs.folder_tracks import FolderTracks

from .conftest import write_mp3

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path


@pytest.fixture(autouse=True)
def _often(monkeypatch: pytest.MonkeyPatch) -> None:
    """Look at the folders every few milliseconds."""
    monkeypatch.setattr(album_indexer, "REFRESH_SECONDS", 0.01)


async def test_an_album_removed_while_its_tags_are_read_stays_removed(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_mp3(root / "Mix" / "a.mp3")
    reading, removed = threading.Event(), threading.Event()
    async with running(root, QuietProducer()) as daemon:
        await until((root / "Mix" / "manifest.json").exists)
        (album_id,) = await daemon.listed()
        real = FolderTracks.read

        def slow(folder: Path, paths: Iterable[Path]) -> FolderTracks:
            found = real(folder, paths)
            if folder.name == "Mix":
                reading.set()
                removed.wait(30)
            return found

        monkeypatch.setattr(FolderTracks, "read", slow)
        write_mp3(root / "Mix" / "b.mp3")
        await until(reading.is_set)
        assert await daemon.remove(album_id) == "removed"
        removed.set()
        # Indexed by a later refresh, so the one that was reading has ended.
        write_mp3(root / "Next" / "a.mp3")
        await until((root / "Next" / "manifest.json").exists)
        assert not (root / "Mix").exists()
        assert [row["name"] for row in (await daemon.listed()).values()] == ["Next"]


async def test_a_track_whose_file_is_away_is_listed_neither_finished_nor_failed(
    root: Path,
) -> None:
    for name in ("a.mp3", "b.mp3"):
        write_mp3(root / "Mix" / name)
    async with running(root, QuietProducer()) as daemon:
        await until((root / "Mix" / "manifest.json").exists)
        (album_id,) = await daemon.listed()
        (root / "Mix" / "b.mp3").unlink()
        manifest = root / "Mix" / "manifest.json"
        await until(lambda: '"pending"' in manifest.read_text())
        row = (await daemon.listed())[album_id]
        assert (row["ready"], row["total"], row["failed"]) == (1, 2, 0)
