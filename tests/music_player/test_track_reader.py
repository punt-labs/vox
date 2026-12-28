"""Tests for what the player reads out of real tagged mp3 files."""

from __future__ import annotations

import logging
import os
import shutil
from typing import TYPE_CHECKING

import pytest
from _audio_files import JPEG, PNG, write_audio

from punt_vox.daemon.music_player.album_cover import CoverShelf
from punt_vox.daemon.music_player.track_reader import TrackReader
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.track_details import TrackDetails

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def album(tmp_path: Path) -> Path:
    directory = tmp_path / "album"
    directory.mkdir()
    return directory


@pytest.fixture
def reader(tmp_path: Path) -> TrackReader:
    return TrackReader(CoverShelf(tmp_path / "covers"))


def _part(index: int, duration_ms: int | None = 1_000) -> PartEntry:
    file = f"{index:03d}.mp3"
    return PartEntry(index, file, PartStatus.READY, duration_ms=duration_ms)


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


def test_the_details_come_from_the_files_in_order(
    album: Path, reader: TrackReader
) -> None:
    write_audio(album / "001.mp3", title="Outrun Driver", bpm="118", key="Am")
    write_audio(album / "002.mp3", title="Dreamwave", key="D Dorian")
    assert reader.read(album, (_part(1), _part(2, 2_000))).tracks == (
        TrackDetails("Outrun Driver", "118 BPM, A minor", 1_000),
        TrackDetails("Dreamwave", "D Dorian", 2_000),
    )


def test_a_length_the_manifest_lacks_is_read_from_the_audio(
    album: Path, reader: TrackReader
) -> None:
    write_audio(album / "001.mp3", ms=3_000)
    (track,) = reader.read(album, (_part(1, None),)).tracks
    assert track.duration_ms == pytest.approx(3_000, abs=60)


@pytest.mark.parametrize("title", [None, "", "002.mp3", "002", " \n "])
def test_a_track_is_never_called_by_its_file_name(
    album: Path, reader: TrackReader, title: str | None
) -> None:
    write_audio(album / "002.mp3", title=title)
    assert reader.read(album, (_part(2),)).tracks[0].title == "Track 2"


def test_each_track_shows_its_own_cover_else_the_albums_first(
    album: Path, reader: TrackReader
) -> None:
    write_audio(album / "001.mp3")
    write_audio(album / "002.mp3", pictures=(JPEG,))
    write_audio(album / "003.mp3", pictures=(PNG,))
    details = reader.read(album, (_part(1), _part(2), _part(3)))
    shown = [details.cover_of(n) for n in (1, 2, 3)]
    assert [cover and cover.read_bytes() for cover in shown] == [JPEG, JPEG, PNG]


class TestUnreadableFiles:
    def test_a_missing_file_keeps_its_row(
        self, album: Path, reader: TrackReader
    ) -> None:
        assert reader.read(album, (_part(2),)).tracks == (
            TrackDetails("Track 2", "", 1_000),
        )

    def test_the_reason_is_logged_once(
        self, album: Path, reader: TrackReader, caplog: pytest.LogCaptureFixture
    ) -> None:
        (album / "001.mp3").write_bytes(b"no audio at all")
        for _ in range(3):
            reader.read(album, (_part(1, None),))
        [message] = _warnings(caplog)
        assert "001.mp3" in message
        assert "HeaderNotFoundError" in message

    def test_a_fault_that_comes_back_is_news(
        self, album: Path, reader: TrackReader, caplog: pytest.LogCaptureFixture
    ) -> None:
        for _ in range(2):
            reader.read(album, (_part(1),))
            write_audio(album / "001.mp3", title="Reel")
            assert reader.read(album, (_part(1),)).tracks[0].title == "Reel"
            (album / "001.mp3").unlink()
        assert len(_warnings(caplog)) == 2

    def test_a_link_out_of_the_album_is_not_followed(
        self, album: Path, reader: TrackReader, tmp_path: Path
    ) -> None:
        secret = write_audio(tmp_path / "secret.mp3", title="Secret")
        (album / "001.mp3").symlink_to(secret)
        assert reader.read(album, (_part(1),)).tracks[0].title == "Track 1"

    def test_a_cover_that_cannot_be_written_costs_only_the_cover(
        self, album: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        (tmp_path / "covers").write_text("a file where the directory should be")
        reader = TrackReader(CoverShelf(tmp_path / "covers"))
        write_audio(album / "001.mp3", title="Reel", pictures=(JPEG,))
        details = reader.read(album, (_part(1),))
        assert (details.tracks[0].title, details.cover_of(1)) == ("Reel", None)
        assert len(_warnings(caplog)) == 1

        (tmp_path / "covers").unlink()
        assert reader.read(album, (_part(1),)).cover_of(1) is not None


class TestReadingAgain:
    def test_an_unchanged_file_is_not_read_again(
        self, album: Path, reader: TrackReader
    ) -> None:
        path = write_audio(album / "001.mp3", title="Reel")
        reader.read(album, (_part(1),))
        status = path.stat()
        # The same size, time and file, so only a second read could tell.
        path.write_bytes(path.read_bytes().replace(b"Reel", b"Jigs"))
        os.utime(path, ns=(status.st_atime_ns, status.st_mtime_ns))
        assert reader.read(album, (_part(1),)).tracks[0].title == "Reel"

    def test_a_changed_file_is(self, album: Path, reader: TrackReader) -> None:
        write_audio(album / "001.mp3", title="Reel")
        reader.read(album, (_part(1),))
        write_audio(album / "001.mp3", title="Slip Jig")
        assert reader.read(album, (_part(1),)).tracks[0].title == "Slip Jig"

    def test_a_cover_deleted_from_the_shelf_comes_back(
        self, album: Path, reader: TrackReader, tmp_path: Path
    ) -> None:
        write_audio(album / "001.mp3", pictures=(JPEG,))
        reader.read(album, (_part(1),))
        shutil.rmtree(tmp_path / "covers")
        cover = reader.read(album, (_part(1),)).cover_of(1)
        assert cover is not None
        assert cover.read_bytes() == JPEG
