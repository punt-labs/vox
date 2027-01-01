"""An album's manifest follows the MP3s in its folder."""

from __future__ import annotations

import asyncio
import errno
import json
import logging
import os
import shutil
import threading
from contextlib import contextmanager
from itertools import count, permutations
from typing import TYPE_CHECKING, Self

import pytest
from _waiting import until
from mutagen import MutagenError
from programs.conftest import QuietProducer, make_creations

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.daemon.programs import album_indexer
from punt_vox.daemon.programs.album_id import export_name
from punt_vox.daemon.programs.album_indexer import AlbumIndexer
from punt_vox.daemon.programs.album_manifest import ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint, TagQuery
from punt_vox.daemon.programs.catalog import Catalog
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.folder_tracks import FolderTracks
from punt_vox.daemon.programs.mp3_file import read_length
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry

from .conftest import settle, silence, write_broken, write_mp3

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable
    from pathlib import Path

    from punt_vox.daemon.programs.album_manifest import AlbumManifest


class _Music:
    """A music root with its catalog and indexer, counting reads and redraws."""

    root: Path
    store: FilesystemProgramStore
    catalog: Catalog
    indexer: AlbumIndexer
    redraws: int
    reads: list[str]
    threads: set[threading.Thread]

    def __new__(cls, root: Path, monkeypatch: pytest.MonkeyPatch) -> Self:
        self = super().__new__(cls)
        self.root = root
        self.store = FilesystemProgramStore(root)
        self.catalog = Catalog(self.store.scan())
        self.catalog.follow(self.store)
        changes = ChangeSignal()
        changes.subscribe(self)
        self.indexer = AlbumIndexer(
            self.catalog, self.store, changes, make_creations(QuietProducer())
        )
        self.redraws = 0
        self.reads = []
        self.threads = set()
        real = FolderTracks.read

        def read(folder: Path, paths: Iterable[Path]) -> FolderTracks:
            self.reads.append(folder.name)
            self.threads.add(threading.current_thread())
            return real(folder, paths)

        monkeypatch.setattr(FolderTracks, "read", read)
        return self

    def notify_changed(self) -> None:
        self.redraws += 1

    async def album(self) -> AlbumManifest:
        """Refresh the indexes and return the only album's manifest."""
        await self.indexer.refresh()
        (album,) = self.catalog.by_tags(TagQuery())
        return album.read()

    def make(self, *ready: int, failed: int = 0) -> Path:
        """Make a vox album named Night with these tracks; return its folder."""
        fingerprint = PromptFingerprint.from_prompts("base", ("one", "two"))
        draft = ManifestDraft(
            self.catalog.mint_id(), AlbumTags("jazz", "calm", "Night"), fingerprint
        )
        album = self.store.create(draft)
        for index in ready:
            file = write_mp3(album.write_target(index), album="Night", genre="jazz")
            album.record(
                PartEntry(index, file.name, PartStatus.READY, 1, prompt=f"p{index}")
            )
        if failed:
            file = album.write_target(failed)
            album.record(
                PartEntry(failed, file.name, PartStatus.FAILED, reason="refused")
            )
        return album.directory


@pytest.fixture
def music(root: Path, monkeypatch: pytest.MonkeyPatch) -> _Music:
    return _Music(root, monkeypatch)


@contextmanager
def _unreadable(path: Path) -> Generator[None]:
    """Fail to read ``path`` as mutagen does without permission to open it."""

    def refused(audio: Path) -> int:
        if audio == path:
            raise MutagenError(PermissionError(errno.EACCES, "Permission denied"))
        return read_length(audio)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("punt_vox.daemon.programs.folder_tracks.read_length", refused)
        yield


def _files(manifest: AlbumManifest) -> list[tuple[int, str]]:
    """Return the number and name of each track that can be played."""
    return [(part.index, part.identity) for part in manifest.ready_parts()]


async def test_a_copied_in_folder_is_indexed_and_a_later_file_joins_it(
    music: _Music,
) -> None:
    folder = music.root / "Été à la plage"
    write_mp3(folder / "Zwei.mp3", album="Summer", genre="17", track="2/3")
    write_mp3(folder / "a first.mp3", album="Summer", genre="17", track="3/3")
    first = await music.album()
    assert (first.tags.name, first.tags.style) == ("Summer", "Rock")
    assert _files(first) == [(1, "Zwei.mp3"), (2, "a first.mp3")]
    assert first.parts[0].duration_ms

    write_mp3(folder / "late.mp3", album="Summer", genre="17", track="1/3")
    grown = await music.album()
    assert _files(grown) == [(1, "late.mp3"), (2, "Zwei.mp3"), (3, "a first.mp3")]
    assert (grown.id, grown.created) == (first.id, first.created)
    assert len(music.catalog.select(TagQuery()).playable_pool()) == 3


async def test_order_is_disc_track_then_file_name(music: _Music) -> None:
    folder = music.root / "Mix"
    write_mp3(folder / "a.mp3", disc="2/2", track="1")
    write_mp3(folder / "z.mp3", disc="1/2", track="2")
    write_mp3(folder / "y.MP3", track="10")
    write_mp3(folder / "b.mp3")
    write_mp3(folder / "c.mp3", track="side A")
    names = [file for _, file in _files(await music.album())]
    assert names == ["z.mp3", "y.MP3", "b.mp3", "c.mp3", "a.mp3"]


async def test_untagged_files_take_the_folder_name(music: _Music) -> None:
    write_mp3(music.root / "Mix" / "a.mp3")
    tags = (await music.album()).tags
    assert (tags.name, tags.style) == ("Mix", "")


async def test_the_commonest_tag_wins(music: _Music) -> None:
    write_mp3(music.root / "Mix" / "1.mp3", album="Rare")
    write_mp3(music.root / "Mix" / "2.mp3", album="Often")
    write_mp3(music.root / "Mix" / "3.mp3", album="Often")
    assert (await music.album()).tags.name == "Often"


async def test_a_name_in_use_is_suffixed_and_stays_so(music: _Music) -> None:
    music.make(1)
    write_mp3(music.root / "Copy" / "a.mp3", album="Night")
    for extra in ("b.mp3", "c.mp3"):
        await music.indexer.refresh()
        assert music.catalog.taken_names() == {"Night", "Night1"}
        write_mp3(music.root / "Copy" / extra, album="Night")


async def test_tags_are_read_only_when_the_count_changes(music: _Music) -> None:
    write_mp3(music.root / "Mix" / "a.mp3", album="Old")
    write_broken(music.root / "Mix" / "broken.mp3")
    await music.album()
    assert (music.reads, music.redraws) == (["Mix"], 1)
    write_mp3(music.root / "Mix" / "a.mp3", album="New")
    assert (await music.album()).tags.name == "Old"
    assert (music.reads, music.redraws) == (["Mix"], 1)
    assert threading.main_thread() not in music.threads


async def test_a_broken_file_is_skipped_and_logged_once(
    music: _Music, caplog: pytest.LogCaptureFixture
) -> None:
    write_mp3(music.root / "Mix" / "a.mp3")
    write_broken(music.root / "Mix" / "broken.mp3")
    await music.album()
    write_mp3(music.root / "Mix" / "b.mp3")
    assert _files(await music.album()) == [(1, "a.mp3"), (2, "b.mp3")]
    assert ["broken.mp3" in r.getMessage() for r in caplog.records] == [True]


async def test_a_folder_of_broken_files_is_no_album(music: _Music) -> None:
    write_broken(music.root / "Mix" / "broken.mp3")
    await music.indexer.refresh()
    assert music.catalog.by_tags(TagQuery()) == ()


async def test_a_deleted_file_and_a_deleted_folder_leave(music: _Music) -> None:
    write_mp3(music.root / "Mix" / "a.mp3")
    write_mp3(music.root / "Mix" / "b.mp3")
    await music.album()
    (music.root / "Mix" / "a.mp3").unlink()
    assert _files(await music.album()) == [(2, "b.mp3")]
    shutil.rmtree(music.root / "Mix")
    await music.indexer.refresh()
    assert music.catalog.by_tags(TagQuery()) == ()


async def test_a_vox_album_keeps_what_tags_cannot_give(music: _Music) -> None:
    folder = music.make(1, 3, failed=2)
    before = await music.album()
    assert music.reads == []
    write_mp3(folder / "bonus.mp3", album="Night", genre="jazz")
    after = await music.album()
    assert [(part.index, part.file) for part in after.parts] == [
        (1, "001.mp3"),
        (2, "002.mp3"),
        (3, "003.mp3"),
        (13, "bonus.mp3"),
    ]
    assert [p.prompt for p in after.parts] == ["p1", None, "p3", None]
    assert after.parts[1].reason == "refused"
    assert after.tags == before.tags
    assert (after.id, after.created) == (before.id, before.created)
    assert after.prompt_fingerprint == before.prompt_fingerprint


async def test_a_track_recorded_while_tags_are_read_is_kept(
    music: _Music, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = music.make(1)
    write_mp3(folder / "bonus.mp3", album="Night")
    read = FolderTracks.read

    def during(path: Path, paths: Iterable[Path]) -> FolderTracks:
        found = read(path, paths)
        file = write_mp3(path / "002.mp3", album="Night")
        entry = PartEntry(2, file.name, PartStatus.READY, 1, prompt="p2")
        music.store.open(path.name).record(entry)
        return found

    monkeypatch.setattr(FolderTracks, "read", during)
    assert [f for _, f in _files(await music.album())] == [
        "001.mp3",
        "002.mp3",
        "bonus.mp3",
    ]


async def test_a_track_indexed_before_it_is_recorded_is_not_listed_twice(
    music: _Music,
) -> None:
    folder = music.make(1)
    write_mp3(folder / "003.mp3", album="Night")
    assert _files(await music.album()) == [(1, "001.mp3"), (3, "003.mp3")]
    made = PartEntry(3, "003.mp3", PartStatus.READY, 1, prompt="p3")
    music.store.open(folder.name).record(made)
    assert (await music.album()).parts[1:] == (made,)


async def test_a_torn_manifest_is_left_alone(music: _Music) -> None:
    write_mp3(music.root / "Mix" / "a.mp3")
    (music.root / "Mix" / "manifest.json").write_text("{torn")
    await music.indexer.refresh()
    assert (music.root / "Mix" / "manifest.json").read_text() == "{torn"


async def test_an_indexed_folder_is_removed_like_any_album(music: _Music) -> None:
    write_mp3(music.root / "Mix" / "a.mp3")
    await music.album()
    (album,) = music.catalog.by_tags(TagQuery())
    album.delete()
    assert not (music.root / "Mix").exists()


async def test_the_manifest_counts_skipped_files_only_when_there_are_some(
    music: _Music,
) -> None:
    write_mp3(music.root / "Mix" / "a.mp3")
    await music.album()
    manifest = music.root / "Mix" / "manifest.json"
    assert "skipped" not in json.loads(manifest.read_text())
    write_broken(music.root / "Mix" / "broken.mp3")
    await music.album()
    assert json.loads(manifest.read_text())["skipped"] == 1


async def test_a_file_still_being_copied_joins_once_it_stops_growing(
    music: _Music,
) -> None:
    write_mp3(music.root / "Mix" / "a.mp3")
    whole = silence(2_000)
    growing = music.root / "Mix" / "big.mp3"
    growing.write_bytes(whole[: len(whole) // 3])
    assert _files(await music.album()) == [(1, "a.mp3")]
    with growing.open("ab") as copy:
        copy.write(whole[len(whole) // 3 :])
    assert _files(await music.album()) == [(1, "a.mp3")]
    assert music.reads == ["Mix"]
    settle(growing)
    grown = await music.album()
    assert _files(grown) == [(1, "a.mp3"), (2, "big.mp3")]
    assert grown.parts[1].duration_ms == pytest.approx(2_000, abs=60)


async def test_a_file_dated_in_the_future_is_indexed(music: _Music) -> None:
    settle(write_mp3(music.root / "Mix" / "a.mp3"), age=-86_400)
    assert _files(await music.album()) == [(1, "a.mp3")]


async def test_a_track_just_made_does_not_index_its_album_again(
    music: _Music,
) -> None:
    folder = music.make(1, 2)
    settle(folder / "002.mp3", age=0)
    assert _files(await music.album()) == [(1, "001.mp3"), (2, "002.mp3")]
    assert music.reads == []


async def test_a_synced_album_waits_for_its_manifest(
    music: _Music, caplog: pytest.LogCaptureFixture
) -> None:
    write_mp3(music.root / "calm-jazz-1a2b3c" / "001.mp3")
    write_mp3(music.root / "calm-jazz-1a2b3c" / "bonus.mp3")
    await music.indexer.refresh()
    await music.indexer.refresh()
    assert not (music.root / "calm-jazz-1a2b3c" / "manifest.json").exists()
    assert ["calm-jazz-1a2b3c" in r.getMessage() for r in caplog.records] == [True]


@pytest.mark.parametrize(
    ("folder", "exported"),
    [
        ("night-drive-1a2b3c", "night-drive_1a2b3c"),
        ("best-facade", "best_facade"),
        ("night-drive_1a2b3c", "night-drive_1a2b3c"),
        ("Summer Mix", "Summer Mix"),
        ("x-DECADE", "x-DECADE"),
    ],
)
async def test_an_exported_folder_is_indexed_without_a_manifest(
    music: _Music, folder: str, exported: str
) -> None:
    """Only a name that the indexer would wait for changes on the way out."""
    assert export_name(folder) == exported
    write_mp3(music.root / exported / "001.mp3", album="Night Drive")
    assert (await music.album()).tags.name == "Night Drive"


@pytest.mark.parametrize("name", ["mix-241224", "x-decade", "best-facade"])
async def test_a_copied_in_folder_that_ends_like_an_album_id_is_indexed(
    music: _Music, name: str
) -> None:
    write_mp3(music.root / name / "01 intro.mp3")
    write_mp3(music.root / name / "a song.mp3")
    assert len(_files(await music.album())) == 2


async def test_tracks_a_sync_brings_after_the_manifest_keep_their_prompts(
    music: _Music,
) -> None:
    folder = music.make(1, 2, 3)
    held = music.root.parent
    for name in ("002.mp3", "003.mp3"):
        (folder / name).rename(held / name)
    partial = await music.album()
    assert _files(partial) == [(1, "001.mp3")]
    assert [p.prompt for p in partial.parts] == ["p1", "p2", "p3"]

    (held / "003.mp3").rename(folder / "003.mp3")
    assert _files(await music.album()) == [(1, "001.mp3"), (3, "003.mp3")]
    (held / "002.mp3").rename(folder / "002.mp3")
    whole = await music.album()
    assert _files(whole) == [(1, "001.mp3"), (2, "002.mp3"), (3, "003.mp3")]
    assert [p.prompt for p in whole.parts] == ["p1", "p2", "p3"]


async def test_a_track_that_comes_back_waits_until_it_is_whole(music: _Music) -> None:
    folder = music.make(1, 2)
    (folder / "002.mp3").unlink()
    await music.album()
    whole = silence(2_000)
    (folder / "002.mp3").write_bytes(whole[: len(whole) // 3])
    assert _files(await music.album()) == [(1, "001.mp3")]


async def test_a_vox_album_is_not_given_a_track_zero(music: _Music) -> None:
    write_mp3(music.make(1) / "000.mp3")
    assert _files(await music.album()) == [(1, "001.mp3"), (13, "000.mp3")]


async def test_a_track_that_cannot_be_opened_keeps_its_entry(music: _Music) -> None:
    folder = music.make(1, 2)
    write_mp3(folder / "bonus.mp3")
    with _unreadable(folder / "002.mp3"):
        entry = (await music.album()).parts[1]
    assert (entry.index, entry.prompt, entry.is_ready) == (2, "p2", True)


async def test_a_new_file_that_cannot_be_opened_is_tried_again(music: _Music) -> None:
    write_mp3(music.root / "Mix" / "a.mp3")
    late = write_mp3(music.root / "Mix" / "b.mp3")
    with _unreadable(late):
        assert _files(await music.album()) == [(1, "a.mp3")]
        await music.album()
        assert music.redraws == 1
    assert _files(await music.album()) == [(1, "a.mp3"), (2, "b.mp3")]


async def test_a_track_that_breaks_keeps_its_prompt_but_does_not_play(
    music: _Music,
) -> None:
    folder = music.make(1, 2)
    write_broken(folder / "002.mp3")
    write_mp3(folder / "bonus.mp3")
    album = await music.album()
    assert _files(album) == [(1, "001.mp3"), (13, "bonus.mp3")]
    assert (album.parts[1].file, album.parts[1].prompt) == ("002.mp3", "p2")
    await music.album()
    assert len(music.reads) == 1


async def test_a_listed_track_written_to_just_now_is_read_once_it_settles(
    music: _Music,
) -> None:
    folder = music.make(1, 2)
    settle(folder / "002.mp3", age=0)
    write_mp3(folder / "bonus.mp3")
    first = await music.album()
    entry = first.parts[1]
    assert (entry.index, entry.prompt, entry.duration_ms) == (2, "p2", 1)
    await music.album()
    assert len(music.reads) == 1
    settle(folder / "002.mp3")
    settled = await music.album()
    await music.album()
    assert len(music.reads) == 2
    assert settled.parts[1].duration_ms == settled.parts[0].duration_ms


@pytest.mark.parametrize("part", [0, 0.1, 0.5])
@pytest.mark.parametrize(
    "order",
    [
        order
        for order in permutations(["manifest", "001", "002 begun", "002", "bonus"])
        if order.index("002 begun") < order.index("002")
    ],
    ids="-".join,
)
async def test_a_synced_album_is_whole_whatever_arrives_first(
    music: _Music, order: tuple[str, ...], part: float
) -> None:
    source = music.make(1, 2)
    write_mp3(source / "bonus.mp3", album="Night", genre="jazz")
    sent = await music.album()
    away = source.rename(music.root.parent / "away")
    await music.indexer.refresh()
    assert music.catalog.by_tags(TagQuery()) == ()

    source.mkdir()
    for item in order:
        if item == "002 begun":
            whole = (away / "002.mp3").read_bytes()
            (source / "002.mp3").write_bytes(whole[: int(len(whole) * part)])
        else:
            name = "manifest.json" if item == "manifest" else f"{item}.mp3"
            shutil.copy2(away / name, source / name)
        await music.indexer.refresh()

    arrived = await music.album()
    assert arrived.id == sent.id
    assert _files(arrived) == [(1, "001.mp3"), (2, "002.mp3"), (13, "bonus.mp3")]
    assert [entry.prompt for entry in arrived.parts] == ["p1", "p2", None]
    assert arrived.parts[1].duration_ms == sent.parts[1].duration_ms


@pytest.mark.parametrize("manifest", [True, False])
async def test_a_folder_that_goes_while_it_is_read_does_not_come_back(
    music: _Music, monkeypatch: pytest.MonkeyPatch, *, manifest: bool
) -> None:
    folder = music.root / "Mix"
    write_mp3(folder / "a.mp3")
    if manifest:
        await music.album()
        write_mp3(folder / "b.mp3")
    read = FolderTracks.read

    def during(path: Path, paths: Iterable[Path]) -> FolderTracks:
        found = read(path, paths)
        shutil.rmtree(path)
        return found

    monkeypatch.setattr(FolderTracks, "read", during)
    await music.indexer.refresh()
    assert not folder.exists()


async def test_a_manifest_that_goes_while_its_folder_is_read_is_not_made_anew(
    music: _Music, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = music.make(1)
    write_mp3(folder / "bonus.mp3")
    read = FolderTracks.read

    def during(path: Path, paths: Iterable[Path]) -> FolderTracks:
        found = read(path, paths)
        (path / "manifest.json").unlink()
        return found

    monkeypatch.setattr(FolderTracks, "read", during)
    await music.indexer.refresh()
    assert not (folder / "manifest.json").exists()


async def test_two_folders_with_one_album_tag_get_two_names(music: _Music) -> None:
    for name in ("One", "Two"):
        write_mp3(music.root / name / "a.mp3", album="Same")
    await music.indexer.refresh()
    assert music.catalog.taken_names() == {"Same", "Same1"}


async def test_a_linked_folder_is_not_followed(music: _Music) -> None:
    write_mp3(music.root.parent / "elsewhere" / "a.mp3")
    (music.root / "link").symlink_to(music.root.parent / "elsewhere")
    await music.indexer.refresh()
    assert not (music.root.parent / "elsewhere" / "manifest.json").exists()


async def test_one_bad_folder_does_not_stop_the_others(
    music: _Music, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("Bad", "Good"):
        write_mp3(music.root / name / "a.mp3")
    save = music.store.save

    def failing(store: FilesystemProgramStore, folder: str, m: AlbumManifest) -> None:
        if folder == "Bad":
            raise OSError(28, "No space left on device")
        save(folder, m)

    monkeypatch.setattr(FilesystemProgramStore, "save", failing)
    await music.indexer.refresh()
    assert [a.locator for a in music.catalog.by_tags(TagQuery())] == ["Good"]


async def test_a_folder_that_cannot_be_written_is_logged_once_per_reason(
    music: _Music, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    write_mp3(music.root / "Mix" / "a.mp3")
    replace, tries = AtomicFile.replace, count()
    errors = {"now": errno.EACCES}

    def refused(file: AtomicFile, text: str, *, mode: int | None = None) -> None:
        if code := errors["now"]:
            name = file.path.with_name(f".manifest.json.{next(tries)}.tmp")
            raise OSError(code, os.strerror(code), str(name))
        replace(file, text, mode=mode)

    monkeypatch.setattr(AtomicFile, "replace", refused)
    for _ in range(3):
        await music.indexer.refresh()
    (line,) = [record.getMessage() for record in caplog.records]
    assert "'Mix'" in line
    assert "Permission denied" in line
    assert "not listed" in line
    assert next(tries) == 3

    errors["now"] = errno.ENOSPC
    await music.indexer.refresh()
    assert len(caplog.records) == 2
    errors["now"] = 0
    assert _files(await music.album()) == [(1, "a.mp3")]

    write_mp3(music.root / "Mix" / "b.mp3")
    errors["now"] = errno.ENOSPC
    await music.indexer.refresh()
    assert len(caplog.records) == 3
    assert "not listed" not in caplog.records[2].getMessage()  # it is, without b.mp3


async def test_a_round_that_fails_is_logged_at_once_and_the_next_one_runs(
    music: _Music, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(album_indexer, "REFRESH_SECONDS", 0)
    rounds, refresh = count(1), AlbumIndexer.refresh
    failing = {1, 2, 3, 5}
    reached = []

    async def failing_at_times(indexer: AlbumIndexer) -> None:
        reached.append(next(rounds))
        if reached[-1] in failing:
            raise RuntimeError(f"broken in round {reached[-1]}")
        await refresh(indexer)

    monkeypatch.setattr(AlbumIndexer, "refresh", failing_at_times)
    job = asyncio.create_task(music.indexer.run())
    await until(lambda: job.done() or len(reached) > 6)
    logged = [record for record in caplog.records if record.exc_info]
    assert [str(r.exc_info[1]) for r in logged if r.exc_info] == [
        "broken in round 1",
        "broken in round 5",
    ]
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job


async def test_the_job_outlives_a_root_that_cannot_be_listed(
    music: _Music, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(album_indexer, "REFRESH_SECONDS", 0.01)
    write_mp3(music.root / "Mix" / "a.mp3")
    scan, failures = os.scandir, [1, 2]

    def scandir(path: Path) -> object:
        if path == music.root and failures:
            failures.pop()
            raise OSError(5, "Input/output error")
        return scan(path)

    monkeypatch.setattr(os, "scandir", scandir)
    job = asyncio.create_task(music.indexer.run())
    await until((music.root / "Mix" / "manifest.json").exists)
    job.cancel()
    assert failures == []


async def test_a_linked_file_is_indexed(music: _Music) -> None:
    real = write_mp3(music.root.parent / "elsewhere.mp3")
    (music.root / "Mix").mkdir()
    (music.root / "Mix" / "link.mp3").symlink_to(real)
    assert _files(await music.album()) == [(1, "link.mp3")]


async def test_a_link_beside_its_folder_is_no_copy(music: _Music) -> None:
    write_mp3(music.root / "Mix" / "a.mp3")
    first = await music.album()
    (music.root / "A link").symlink_to(music.root / "Mix")
    for _ in range(3):
        assert (await music.album()).id == first.id


async def test_a_copy_with_no_track_yet_is_an_album_of_its_own(music: _Music) -> None:
    folder = music.make(1)
    first = await music.album()
    copy = music.root / "Copy"
    copy.mkdir()
    shutil.copy(folder / "manifest.json", copy)
    await music.indexer.refresh()
    albums = {a.locator: a.read() for a in music.catalog.by_tags(TagQuery())}
    assert albums[folder.name] == first
    assert albums["Copy"].id != first.id
    # Its track is copied last, and is known by its prompt.
    shutil.copy(folder / "001.mp3", copy)
    settle(copy / "001.mp3")
    await music.indexer.refresh()
    (part,) = music.store.open("Copy").manifest().parts
    assert (part.status, part.prompt) == (PartStatus.READY, "p1")


async def test_a_copied_folder_is_no_error_in_the_log(
    music: _Music, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="punt_vox.daemon.programs")
    write_mp3(music.root / "Mix" / "a.mp3")
    await music.album()
    shutil.copytree(music.root / "Mix", music.root / "Mix 2")
    caplog.clear()
    for _ in range(3):
        await music.indexer.refresh()
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        ("INFO", "one album is in more than one folder (Mix, Mix 2); listing 'Mix'"),
        ("INFO", "music: the copy in 'Mix 2' is now an album of its own, 'Mix 2'"),
    ]


async def test_a_fault_is_logged_again_for_a_new_folder_of_the_same_name(
    music: _Music, caplog: pytest.LogCaptureFixture
) -> None:
    folder = music.root / "Mix"
    counts: list[int] = []
    with pytest.MonkeyPatch.context() as patch:

        def refused(_file: AtomicFile, _text: str) -> None:
            raise PermissionError(errno.EACCES, "Permission denied")

        patch.setattr(AtomicFile, "replace", refused)
        for _ in range(2):
            write_mp3(folder / "a.mp3")
            write_broken(folder / "b.mp3")
            await music.indexer.refresh()
            await music.indexer.refresh()
            counts.append(len(caplog.records))
            shutil.rmtree(folder)
            await music.indexer.refresh()
    # The broken file and the folder: once each time the folder is there.
    assert counts == [2, 4]


async def test_a_root_that_stays_unlistable_is_logged_once(
    music: _Music, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    rounds: list[int] = []

    def refused(_indexer: AlbumIndexer) -> list[Path]:
        rounds.append(1)
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(album_indexer, "REFRESH_SECONDS", 0.001)
    monkeypatch.setattr(AlbumIndexer, "_folders", refused)
    job = asyncio.create_task(music.indexer.run())
    await until(lambda: len(rounds) > 3)
    job.cancel()
    assert len([r for r in caplog.records if "cannot look" in r.getMessage()]) == 1
