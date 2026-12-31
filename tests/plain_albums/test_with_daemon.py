"""Folders indexed while a daemon runs, as its clients see them."""

from __future__ import annotations

import errno
import json
import shutil
import threading
from typing import TYPE_CHECKING, Self, cast, final

import pytest
from _audio_files import SilentProducer
from _waiting import until
from programs.conftest import QuietProducer
from remove_album.daemon import running

from punt_vox.daemon.programs import album_indexer
from punt_vox.daemon.programs.filesystem_store import FilesystemPartStore
from punt_vox.daemon.programs.folder_tracks import FolderTracks
from punt_vox.daemon.programs.producer_errors import ProducerUnavailableError

from .conftest import settle, write_mp3

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.part_entry import PartEntry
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
        await until(lambda: not daemon.service.creator.making())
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
        await until(lambda: not daemon.service.creator.making())
        assert sorted(plan.asked) == list(range(3, 13))
        assert len(await daemon.listed()) == 1


async def test_a_track_a_creation_could_not_record_is_left_to_it(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record, is_full = FilesystemPartStore.record, True

    def refuse_the_first(store: FilesystemPartStore, entry: PartEntry) -> None:
        if is_full and entry.index == 1:
            raise OSError(errno.ENOSPC, "No space left on device")
        record(store, entry)

    monkeypatch.setattr(FilesystemPartStore, "record", refuse_the_first)
    async with running(root, _Plan()) as daemon:
        album_id = await daemon.create("techno")
        await until(lambda: not daemon.service.creator.making())
        (folder,) = root.iterdir()
        manifest = folder / "manifest.json"
        settle(folder / "001.mp3")
        write_mp3(folder / "bonus.mp3")
        await until(lambda: "bonus.mp3" in manifest.read_text())
        row = (await daemon.listed())[album_id]
        assert (row["ready"], len(cast("list[str]", row["unrecorded"]))) == (12, 1)
        assert "001.mp3" not in manifest.read_text()

        # Asking again records it, with its prompt, and pays for nothing.
        is_full = False
        assert await daemon.create("techno") == album_id
        row = (await daemon.listed())[album_id]
        assert (row["ready"], row["unrecorded"]) == (13, [])
        first = json.loads(manifest.read_text())["parts"][0]
        assert (first["file"], "variation 1" in first["prompt"]) == ("001.mp3", True)


async def test_a_copied_album_is_an_album_of_its_own(root: Path) -> None:
    write_mp3(root / "Mix" / "a.mp3")
    async with running(root, QuietProducer()) as daemon:
        await until((root / "Mix" / "manifest.json").exists)
        (original,) = await daemon.listed()
        shutil.copytree(root / "Mix", root / "Mix 2")
        write_mp3(root / "Mix 2" / "own.mp3")
        copied = root / "Mix 2" / "manifest.json"
        await until(lambda: original not in copied.read_text())
        # A refresh may have found the copy before own.mp3 was in it.
        await until(lambda: "own.mp3" in copied.read_text())
        rows = {row["name"]: row["ready"] for row in (await daemon.listed()).values()}
        assert rows == {"Mix": 1, "Mix 2": 2}
        assert await daemon.remove(original) == "removed"
        assert [path.name for path in root.iterdir()] == ["Mix 2"]
        assert [row["name"] for row in (await daemon.listed()).values()] == ["Mix 2"]


async def test_music_on_goes_on_with_the_original_of_a_copied_album(root: Path) -> None:
    plan = _Plan(left=2)
    async with running(root, plan) as daemon:
        album_id = await daemon.create("techno")
        await until(lambda: not daemon.service.creator.making())
        name = (await daemon.listed())[album_id]["name"]
        (folder,) = root.iterdir()
        # A name that sorts first and ends like an album's own folder.
        copy = shutil.copytree(folder, root / f"Backup {folder.name}")
        manifest = copy / "manifest.json"
        await until(lambda: album_id not in manifest.read_text())
        assert album_id in (folder / "manifest.json").read_text()
        assert {r["name"] for r in (await daemon.listed()).values()} == {
            name,
            f"{name}1",
        }
        prompts = [part["prompt"] for part in json.loads(manifest.read_text())["parts"]]
        assert ["variation 1" in prompts[0], "variation 2" in prompts[1]] == [True] * 2

        plan.left = 12
        plan.asked.clear()
        assert await daemon.create("techno") == album_id
        await until(lambda: not daemon.service.creator.making())
        assert sorted(plan.asked) == list(range(3, 13))
        # The original is whole now, and the copy still is not.
        plan.asked.clear()
        assert await daemon.create("techno") == album_id
        assert plan.asked == []


async def test_a_titled_retry_goes_on_with_the_album_numbered_after_the_title(
    root: Path,
) -> None:
    write_mp3(root / "Night" / "a.mp3")
    plan = _Plan(left=2)
    async with running(root, plan) as daemon:
        await until((root / "Night" / "manifest.json").exists)

        async def ask(base: str) -> str:
            plan.asked.clear()
            variations = [f"variation {i}" for i in range(1, 13)]
            reply = await daemon.ask(
                "program_create",
                style="techno",
                name="Night",
                base_prompt=base,
                variations=variations,
            )
            await until(lambda: not daemon.service.creator.making())
            return str(reply["album"])

        assert await ask("dark") == "Night1"
        plan.left = 12
        assert await ask("dark") == "Night1"
        assert sorted(plan.asked) == list(range(3, 13))
        assert await ask("dark") == "Night1"
        assert plan.asked == []
        # Other prompts under that title are another album.
        assert await ask("bright") == "Night2"
        assert len(plan.asked) == 12


@pytest.mark.parametrize("prompted", [True, False])
async def test_a_copy_made_while_voxd_is_stopped_is_the_one_made_new(
    root: Path, *, prompted: bool
) -> None:
    async with running(root, _Plan(left=2)) as daemon:
        if prompted:
            await daemon.create("techno")
            await until(lambda: not daemon.service.creator.making())
        else:
            write_mp3(root / "Mix" / "a.mp3")
            await until((root / "Mix" / "manifest.json").exists)
    (folder,) = root.iterdir()
    before = (folder / "manifest.json").read_text()
    copy = shutil.copytree(folder, root / f"A {folder.name}") / "manifest.json"

    async with running(root, _Plan()) as daemon:
        await until(lambda: copy.read_text() != before)
        assert (folder / "manifest.json").read_text() == before
        assert len(await daemon.listed()) == 2
