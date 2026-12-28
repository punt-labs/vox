"""Folders indexed while a daemon runs, as its clients see them."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Self, final

import pytest
from _audio_files import SilentProducer
from _waiting import until
from programs.conftest import QuietProducer
from remove_album.daemon import running

from punt_vox.daemon.programs import album_indexer
from punt_vox.daemon.programs.folder_tracks import FolderTracks
from punt_vox.daemon.programs.producer_errors import ProducerUnavailableError

from .conftest import write_mp3

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.producer import PartSpec


@final
class _Plan:
    """A provider whose plan covers the first ``left`` tracks, and what it was asked."""

    __slots__ = ("_silent", "asked", "left")
    _silent: SilentProducer
    asked: list[int]
    left: int

    def __new__(cls, left: int = 12) -> Self:
        self = super().__new__(cls)
        self._silent = SilentProducer(200)
        self.asked = []
        self.left = left
        return self

    async def produce(self, spec: PartSpec, target: Path) -> Part:
        self.asked.append(spec.index)
        if spec.index > self.left:
            raise ProducerUnavailableError("the plan is used up")
        return await self._silent.produce(spec, target)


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


async def test_copied_in_music_does_not_make_a_retry_pay_twice(root: Path) -> None:
    plan = _Plan(left=2)
    async with running(root, plan) as daemon:
        album_id = await daemon.create("techno")
        await until(lambda: not daemon.service.creator.locators())
        before = (await daemon.listed())[album_id]
        assert (before["ready"], before["unmade"]) == (2, 10)
        (folder,) = root.iterdir()
        for name in "abc":
            write_mp3(folder / f"{name}.mp3", album="Greatest Hits", genre="Rock")
        manifest = folder / "manifest.json"
        await until(lambda: "c.mp3" in manifest.read_text())
        after = (await daemon.listed())[album_id]
        assert (after["name"], after["style"]) == (before["name"], "techno")

        plan.left = 12
        plan.asked.clear()
        assert await daemon.create("techno") == album_id
        await until(lambda: not daemon.service.creator.locators())
        assert sorted(plan.asked) == list(range(3, 13))
        assert len(await daemon.listed()) == 1
