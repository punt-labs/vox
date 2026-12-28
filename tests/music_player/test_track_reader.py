"""Tests for what the player reads out of real tagged mp3 files."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

import pytest
from _audio_files import JPEG, PNG, write_audio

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
    return TrackReader(tmp_path / "covers")


def _part(
    index: int, duration_ms: int | None = None, prompt: str | None = None
) -> PartEntry:
    return PartEntry(
        index,
        f"{index:03d}.mp3",
        PartStatus.READY,
        duration_ms=duration_ms,
        prompt=prompt,
    )


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


def _shown(track: TrackDetails) -> tuple[str, str]:
    return (track.title, track.tempo_and_key)


def test_the_details_come_from_the_files_in_order(
    album: Path, reader: TrackReader
) -> None:
    write_audio(album / "001.mp3", title="Outrun Driver", bpm="118", key="Am")
    write_audio(album / "002.mp3", title="Dreamwave", key="D Dorian")
    tracks = reader.read(album, (_part(1), _part(2))).tracks
    assert [_shown(track) for track in tracks] == [
        ("Outrun Driver", "118 BPM, A minor"),
        ("Dreamwave", "D Dorian"),
    ]


def test_the_length_is_the_audios_whatever_the_manifest_says(
    album: Path, reader: TrackReader
) -> None:
    write_audio(album / "001.mp3", ms=3_000)
    (track,) = reader.read(album, (_part(1, 99_000),)).tracks
    assert track.duration_ms == pytest.approx(3_000, abs=60)


def test_a_file_with_only_a_title_shows_only_that(
    album: Path, reader: TrackReader
) -> None:
    write_audio(album / "001.mp3", title="Who controls Cedar?", artist="Someone")
    (track,) = reader.read(album, (_part(1),)).tracks
    assert _shown(track) == ("Who controls Cedar?", "")


_PROMPT = "outrun driver at 118 BPM in C major, punchy gated snare, saw-wave lead"


class TestATitleThatIsAPrompt:
    @pytest.mark.parametrize("recorded", [None, f"polished production, {_PROMPT}"])
    def test_it_is_named_as_a_new_track_would_be(
        self, album: Path, reader: TrackReader, recorded: str | None
    ) -> None:
        write_audio(album / "001.mp3", title=_PROMPT, artist="vox")
        (track,) = reader.read(album, (_part(1, prompt=recorded),)).tracks
        assert _shown(track) == ("Outrun Driver", "118 BPM, C major")

    def test_a_short_one_is_known_by_its_tempo(
        self, album: Path, reader: TrackReader
    ) -> None:
        write_audio(album / "001.mp3", title="reel at 116 BPM in G", artist="vox")
        (track,) = reader.read(album, (_part(1),)).tracks
        assert _shown(track) == ("Reel", "116 BPM, G")

    def test_a_tempo_and_key_in_the_tags_win(
        self, album: Path, reader: TrackReader
    ) -> None:
        write_audio(album / "001.mp3", title=_PROMPT, artist="vox", bpm="90", key="Dm")
        (track,) = reader.read(album, (_part(1),)).tracks
        assert _shown(track) == ("Outrun Driver", "90 BPM, D minor")

    @pytest.mark.parametrize(
        ("artist", "recorded"),
        [
            ("Someone Else", None),
            ("vox", "fast reel, fiddle lead"),
        ],
    )
    def test_a_long_real_title_is_left_alone(
        self, album: Path, reader: TrackReader, artist: str, recorded: str | None
    ) -> None:
        title = "Symphony No. 5 in C minor, Op. 67: Allegro con brio"
        write_audio(album / "001.mp3", title=title, artist=artist)
        (track,) = reader.read(album, (_part(1, prompt=recorded),)).tracks
        assert _shown(track) == (title, "")


@pytest.mark.parametrize("title", [None, "", "002.mp3", "002", " \n "])
def test_a_track_is_never_called_by_its_file_name(
    album: Path, reader: TrackReader, title: str | None
) -> None:
    write_audio(album / "002.mp3", title=title)
    assert reader.read(album, (_part(2),)).tracks[0].title == "Track 2"


def test_tracks_with_the_same_cover_share_one_file(
    album: Path, reader: TrackReader, tmp_path: Path
) -> None:
    for n in (1, 2):
        write_audio(album / f"{n:03d}.mp3", pictures=(JPEG,))
    details = reader.read(album, (_part(1), _part(2)))
    cover = details.cover_of(2)
    assert [cover] == list((tmp_path / "covers").iterdir())
    assert cover is not None
    assert cover.suffix == ".jpeg"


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
        assert reader.read(album, (_part(2, 1_000),)).tracks == (
            TrackDetails("Track 2", "", 1_000),
        )

    def test_the_reason_is_logged_once(
        self, album: Path, reader: TrackReader, caplog: pytest.LogCaptureFixture
    ) -> None:
        (album / "001.mp3").write_bytes(b"no audio at all")
        for _ in range(3):
            reader.read(album, (_part(1),))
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

    def test_a_cover_that_cannot_be_written_costs_only_the_cover(
        self, album: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        (tmp_path / "covers").write_text("a file where the directory should be")
        reader = TrackReader(tmp_path / "covers")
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
