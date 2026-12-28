"""An album's manifest follows the MP3s in its folder."""

from __future__ import annotations

import json
import shutil
import threading
from typing import TYPE_CHECKING, Self

import pytest

from punt_vox.daemon.programs.album_indexer import AlbumIndexer
from punt_vox.daemon.programs.album_manifest import ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint, TagQuery
from punt_vox.daemon.programs.catalog import Catalog
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.folder_tracks import FolderTracks
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry

from .conftest import settle, silence, write_broken, write_mp3

if TYPE_CHECKING:
    from collections.abc import Iterable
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
        self.indexer = AlbumIndexer(self.catalog, self.store, changes)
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


def _files(manifest: AlbumManifest) -> list[tuple[int, str]]:
    return [(part.index, part.file) for part in manifest.parts]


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
    assert _files(await music.album()) == [(1, "b.mp3")]
    shutil.rmtree(music.root / "Mix")
    await music.indexer.refresh()
    assert music.catalog.by_tags(TagQuery()) == ()


async def test_a_vox_album_keeps_what_tags_cannot_give(music: _Music) -> None:
    folder = music.make(1, 3, failed=2)
    before = await music.album()
    assert music.reads == []
    write_mp3(folder / "bonus.mp3", album="Night", genre="jazz")
    after = await music.album()
    assert _files(after) == [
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


async def test_a_synced_album_waits_for_its_manifest(music: _Music) -> None:
    write_mp3(music.root / "calm-jazz-1a2b3c" / "001.mp3")
    await music.indexer.refresh()
    assert not (music.root / "calm-jazz-1a2b3c" / "manifest.json").exists()


async def test_a_linked_file_is_indexed(music: _Music) -> None:
    real = write_mp3(music.root.parent / "elsewhere.mp3")
    (music.root / "Mix").mkdir()
    (music.root / "Mix" / "link.mp3").symlink_to(real)
    assert _files(await music.album()) == [(1, "link.mp3")]
