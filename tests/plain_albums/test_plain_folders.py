"""Which folders are albums, what a look reads, and what it says of bad files."""

from __future__ import annotations

import logging
import os
import shutil
from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.programs.plain_album import PlainTrack
from punt_vox.daemon.programs.plain_folders import PlainFolders

from .conftest import later, write_mp3

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def folders(root: Path) -> PlainFolders:
    return PlainFolders(root, later)


def _files(folders: PlainFolders, folder: str) -> list[str]:
    """Look again, and return the album's files in playing order."""
    folders.look()
    album = folders.albums.get(folder)
    return [] if album is None else [part.file for part in album.manifest.parts]


class TestWhatIsAnAlbum:
    def test_empty_missing_and_audio_free_folders_are_not(self, root: Path) -> None:
        (root / "empty").mkdir()
        (root / "notes").mkdir()
        (root / "notes" / "a.txt").write_text("x")
        folders = PlainFolders(root, later)
        folders.look()
        assert folders.albums == {}
        nowhere = PlainFolders(root / "missing", later)
        nowhere.look()
        assert nowhere.albums == {}

    def test_only_regular_files_directly_inside_count(
        self, root: Path, folders: PlainFolders
    ) -> None:
        outside = write_mp3(root.parent / "elsewhere" / "outside.mp3")
        folder = root / "Mix"
        write_mp3(folder / "in.MP3")
        write_mp3(folder / "deeper" / "nested.mp3")
        (folder / "link.mp3").symlink_to(outside)
        (folder / "folder.mp3").mkdir()
        os.mkfifo(folder / "pipe.mp3")
        assert _files(folders, "Mix") == ["in.MP3"]

    def test_a_linked_or_hidden_folder_is_not(
        self, root: Path, folders: PlainFolders
    ) -> None:
        write_mp3(root.parent / "elsewhere" / "a.mp3")
        (root / "linked").symlink_to(root.parent / "elsewhere")
        write_mp3(root / ".stversions" / "a.mp3")
        folders.look()
        assert folders.albums == {}

    @pytest.mark.parametrize(
        "manifest",
        ["manifest.json", ".manifest.json.x1.tmp", ".syncthing.manifest.json.tmp"],
    )
    def test_a_folder_with_any_manifest_is_not(
        self, root: Path, folders: PlainFolders, manifest: str
    ) -> None:
        write_mp3(root / "Mix" / "a.mp3")
        (root / "Mix" / manifest).write_text("{torn")
        assert _files(folders, "Mix") == []

    def test_a_vox_album_that_lacks_its_manifest_is_not(
        self, root: Path, folders: PlainFolders, caplog: pytest.LogCaptureFixture
    ) -> None:
        write_mp3(root / "night-drive-5c11af" / "001.mp3")
        assert _files(folders, "night-drive-5c11af") == []
        folders.look()
        (record,) = caplog.records
        assert "a vox album without its manifest" in record.getMessage()

    def test_the_same_folder_with_renamed_files_is(
        self, root: Path, folders: PlainFolders
    ) -> None:
        write_mp3(root / "night-drive-5c11af" / "Night Drive.mp3")
        assert _files(folders, "night-drive-5c11af") == ["Night Drive.mp3"]


class TestAFolderStillChanging:
    def test_is_listed_only_once_it_is_quiet(self, root: Path) -> None:
        write_mp3(root / "Mix" / "a.mp3")
        now = (root / "Mix").stat().st_ctime
        times = iter([now + 0.5, now + 3])
        folders = PlainFolders(root, lambda: next(times))
        assert _files(folders, "Mix") == []
        assert _files(folders, "Mix") == ["a.mp3"]

    def test_keeps_what_was_known_until_it_is_quiet(self, root: Path) -> None:
        write_mp3(root / "Mix" / "a.mp3")
        clock = [later()]
        folders = PlainFolders(root, lambda: clock[0])
        assert _files(folders, "Mix") == ["a.mp3"]
        write_mp3(root / "Mix" / "b.mp3")
        clock[0] = (root / "Mix").stat().st_ctime
        assert _files(folders, "Mix") == ["a.mp3"]
        clock[0] = later()
        assert _files(folders, "Mix") == ["a.mp3", "b.mp3"]


class TestBadFiles:
    def test_are_skipped_and_logged_once(
        self, root: Path, folders: PlainFolders, caplog: pytest.LogCaptureFixture
    ) -> None:
        write_mp3(root / "Mix" / "good.mp3")
        (root / "Mix" / "text.mp3").write_text("this is no audio " * 50)
        (root / "Mix" / "empty.mp3").touch()
        (root / "Mix" / "back\\slash.mp3").write_bytes(b"")
        with caplog.at_level(logging.WARNING):
            assert _files(folders, "Mix") == ["good.mp3"]
            write_mp3(root / "Mix" / "another.mp3")
            assert _files(folders, "Mix") == ["another.mp3", "good.mp3"]
        skipped = [r.getMessage() for r in caplog.records]
        assert len(skipped) == 3
        assert all("'Mix': skipping " in line for line in skipped)

    def test_a_folder_of_only_bad_files_is_no_album_and_is_read_once(
        self, root: Path, folders: PlainFolders, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (root / "Mix").mkdir()
        (root / "Mix" / "text.mp3").write_text("no audio")
        assert _files(folders, "Mix") == []
        reads = _count_reads(monkeypatch)
        assert _files(folders, "Mix") == []
        assert reads == []

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
    def test_an_unreadable_file_is_tried_again(
        self, root: Path, folders: PlainFolders
    ) -> None:
        write_mp3(root / "Mix" / "a.mp3")
        locked = write_mp3(root / "Mix" / "b.mp3")
        locked.chmod(0)
        assert _files(folders, "Mix") == ["a.mp3"]
        locked.chmod(0o600)
        assert _files(folders, "Mix") == ["a.mp3", "b.mp3"]


def _count_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the name of each file whose tags are read from here on."""
    reads: list[str] = []
    real = PlainFolders._track  # pyright: ignore[reportPrivateUsage]

    def track(path: Path, stamp: tuple[int, int, int, int]) -> PlainTrack:
        reads.append(path.name)
        return real(path, stamp)

    monkeypatch.setattr(PlainFolders, "_track", staticmethod(track))
    return reads


class TestWhatIsReadAgain:
    def test_only_new_and_changed_files(
        self, root: Path, folders: PlainFolders, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write_mp3(root / "Mix" / "a.mp3", album="Old")
        write_mp3(root / "Mix" / "b.mp3", album="Old")
        folders.look()
        reads = _count_reads(monkeypatch)
        folders.look()
        assert reads == []
        write_mp3(root / "Mix" / "b.mp3", album="New")
        write_mp3(root / "Mix" / "c.mp3", album="New")
        folders.look()
        assert reads == ["b.mp3", "c.mp3"]
        assert folders.albums["Mix"].manifest.tags.name == "New"

    def test_a_removed_folder_is_forgotten(
        self, root: Path, folders: PlainFolders
    ) -> None:
        write_mp3(root / "Mix" / "a.mp3")
        assert _files(folders, "Mix") == ["a.mp3"]
        shutil.rmtree(root / "Mix")
        assert _files(folders, "Mix") == []
