"""Tests for EdgeTrim and EdgeTrimmedMusic: dead air cut from generated tracks."""

from __future__ import annotations

import logging
import os
import stat
from array import array
from pathlib import Path
from typing import final

import pytest
from levels import meter
from mutagen.id3 import ID3
from pydub.exceptions import CouldntEncodeError
from pydub.generators import Sine
from pydub.silence import detect_leading_silence

from punt_vox.core.types.track_request import TrackRequest
from punt_vox.daemon._audio import AudioSegment
from punt_vox.daemon.programs.edge_trim import EdgeTrim, EdgeTrimmedMusic
from punt_vox.daemon.programs.loudness_level import LoudnessTarget
from punt_vox.daemon.programs.mp3_file import read_tags
from punt_vox.daemon.programs.music_producer import LengthPolicy, MusicProducer
from punt_vox.daemon.programs.music_volume import MUSIC_VOLUME
from punt_vox.daemon.programs.part_tags import PartTags
from punt_vox.daemon.programs.producer import PartSpec


def _track(path: Path, lead_ms: int, tone_ms: int, tail_ms: int) -> Path:
    """Write a tone padded with ``lead_ms`` and ``tail_ms`` of digital silence."""
    tone = Sine(440).to_audio_segment(duration=tone_ms, volume=-12.0)
    padded = (
        AudioSegment.silent(duration=lead_ms, frame_rate=44100)
        + tone
        + AudioSegment.silent(duration=tail_ms, frame_rate=44100)
    )
    padded.export(str(path), format="mp3")
    return path


def _edges(path: Path) -> tuple[int, int]:
    audio = AudioSegment.from_mp3(str(path))
    return detect_leading_silence(audio), detect_leading_silence(audio.reverse())


@final
class PaddedMusicProvider:
    """A MusicProvider double whose track opens on 2 s and ends on 3 s of silence."""

    __slots__ = ()

    @property
    def model(self) -> str:
        return "music_test"

    async def generate_track(self, request: TrackRequest, output_path: Path) -> Path:
        return _track(output_path, lead_ms=2000, tone_ms=1000, tail_ms=3000)


class TestEdgeTrimmedMusic:
    async def test_produced_part_has_no_dead_air_and_keeps_its_tags(
        self, tmp_path: Path
    ) -> None:
        music = EdgeTrimmedMusic(PaddedMusicProvider(), EdgeTrim())
        tags = PartTags(title="calm", album="mix", genre="lofi", index=1, total=12)
        target = tmp_path / "001.mp3"

        await MusicProducer(music, LengthPolicy()).produce(
            PartSpec(prompt="calm", index=1, tags=tags), target
        )

        lead, tail = _edges(target)
        assert lead <= 60
        assert tail <= 60
        assert ID3(target)["TIT2"].text == ["calm"]
        assert read_tags(target).origin.model == "music_test"


class TestEdgeTrimLevels:
    async def test_a_quiet_and_a_loud_track_come_out_at_the_same_loudness(
        self, tmp_path: Path
    ) -> None:
        quiet, loud = tmp_path / "quiet.mp3", tmp_path / "loud.mp3"
        Sine(440).to_audio_segment(duration=4000, volume=-30.0).export(
            str(quiet), format="mp3"
        )
        Sine(440).to_audio_segment(duration=4000, volume=-3.0).export(
            str(loud), format="mp3"
        )

        level = LoudnessTarget()
        EdgeTrim().apply(quiet, await level.gain_for(quiet))
        EdgeTrim().apply(loud, await level.gain_for(loud))

        assert meter.loudness(quiet).integrated_lufs == pytest.approx(-18.0, abs=1.0)
        assert meter.loudness(loud).integrated_lufs == pytest.approx(-18.0, abs=1.0)

    async def test_the_gain_stops_at_the_peak_ceiling(self, tmp_path: Path) -> None:
        # Ten spikes a second near full scale over silence: very quiet on
        # average, so the target asks for a large gain that would clip.
        samples = array("h", bytes(2 * 44100 * 4))
        for start in range(0, len(samples), 4410):
            samples[start] = 26000
        track = tmp_path / "peaky.mp3"
        AudioSegment(
            data=samples.tobytes(), sample_width=2, frame_rate=44100, channels=1
        ).export(str(track), format="mp3", bitrate="128k")

        EdgeTrim(silence_dbfs=-90.0).apply(
            track, await LoudnessTarget().gain_for(track)
        )

        level = meter.loudness(track)
        assert level.true_peak_dbtp <= -0.5
        assert level.integrated_lufs < -23.0

    async def test_silence_is_judged_after_the_gain(self, tmp_path: Path) -> None:
        """A quiet track is raised before its edges are judged, so it stays whole.

        At -40 and -45 dBFS the whole file is under the playback floor; judged
        before the gain it would be all silence. Raised about 25 dB, it plays.
        """
        body = Sine(440).to_audio_segment(duration=1500, volume=-40.0)
        tail = Sine(440).to_audio_segment(duration=1500, volume=-45.0)
        track = tmp_path / "t.mp3"
        (body + tail).export(str(track), format="mp3")

        gain_db = await LoudnessTarget().gain_for(track)
        EdgeTrim(MUSIC_VOLUME.silence_floor_dbfs).apply(track, gain_db)

        assert AudioSegment.from_mp3(str(track)).duration_seconds >= 2.9
        assert meter.loudness(track).integrated_lufs == pytest.approx(-18.0, abs=1.0)


class TestEdgeTrim:
    def test_cuts_leading_and_trailing_silence(self, tmp_path: Path) -> None:
        track = _track(tmp_path / "t.mp3", lead_ms=2000, tone_ms=1500, tail_ms=4000)

        EdgeTrim().apply(track)

        lead, tail = _edges(track)
        assert lead <= 60
        assert tail <= 60
        assert 1.4 <= AudioSegment.from_mp3(str(track)).duration_seconds <= 1.6

    def test_leaves_a_track_without_dead_air_or_gain_untouched(
        self, tmp_path: Path
    ) -> None:
        track = _track(tmp_path / "t.mp3", lead_ms=0, tone_ms=1500, tail_ms=0)
        before = track.read_bytes()

        EdgeTrim().apply(track)

        assert track.read_bytes() == before

    def test_leaves_an_all_silent_track_untouched(self, tmp_path: Path) -> None:
        track = tmp_path / "t.mp3"
        AudioSegment.silent(duration=1000).export(str(track), format="mp3")
        before = track.read_bytes()

        EdgeTrim().apply(track)

        assert track.read_bytes() == before

    def test_keeps_sound_quieter_than_the_music_but_above_the_floor(
        self, tmp_path: Path
    ) -> None:
        """A soft intro at -40 dBFS is music, not dead air, and must survive."""
        intro = Sine(220).to_audio_segment(duration=1000, volume=-40.0)
        body = Sine(440).to_audio_segment(duration=1000, volume=-12.0)
        track = tmp_path / "t.mp3"
        (intro + body).export(str(track), format="mp3")

        EdgeTrim().apply(track)

        assert AudioSegment.from_mp3(str(track)).duration_seconds >= 1.9

    def test_a_tail_heard_below_the_silence_floor_is_cut(self, tmp_path: Path) -> None:
        """A fade at -45 dBFS is above the file floor but plays below -50 dB."""
        body = Sine(440).to_audio_segment(duration=1500, volume=-12.0)
        fade = Sine(440).to_audio_segment(duration=1500, volume=-45.0)
        track = tmp_path / "t.mp3"
        (body + fade).export(str(track), format="mp3")

        EdgeTrim(MUSIC_VOLUME.silence_floor_dbfs).apply(track)

        assert AudioSegment.from_mp3(str(track)).duration_seconds <= 1.6

    def test_the_playback_floor_keeps_a_soft_intro_heard_above_it(
        self, tmp_path: Path
    ) -> None:
        """An intro at -30 dBFS plays above -50 dB: it is music, and stays."""
        intro = Sine(220).to_audio_segment(duration=1000, volume=-30.0)
        body = Sine(440).to_audio_segment(duration=1000, volume=-12.0)
        track = tmp_path / "t.mp3"
        (intro + body).export(str(track), format="mp3")

        EdgeTrim(MUSIC_VOLUME.silence_floor_dbfs).apply(track)

        assert AudioSegment.from_mp3(str(track)).duration_seconds >= 1.9

    def test_an_intro_whose_peaks_play_above_the_floor_is_kept(
        self, tmp_path: Path
    ) -> None:
        # A sine's RMS sits 3 dB under its peak: at a -40 dBFS floor, a -38.5
        # dBFS-peak intro (RMS -41.5) is heard above the floor and stays.
        intro = Sine(440).to_audio_segment(duration=1000, volume=-38.5)
        body = Sine(440).to_audio_segment(duration=2000, volume=-6.0)
        track = tmp_path / "t.mp3"
        (intro + body + AudioSegment.silent(duration=500)).export(
            str(track), format="mp3", bitrate="128k"
        )

        EdgeTrim(silence_dbfs=-40.0).apply(track)

        assert AudioSegment.from_mp3(str(track)).duration_seconds >= 2.9

    def test_a_level_change_alone_keeps_the_edges_unfaded(self, tmp_path: Path) -> None:
        track = tmp_path / "t.mp3"
        Sine(440).to_audio_segment(duration=2000, volume=-12.0).export(
            str(track), format="mp3", bitrate="128k"
        )

        EdgeTrim().apply(track, gain_db=-6.0)

        out = AudioSegment.from_mp3(str(track))
        body = out[500:1500].max
        assert out[:3].max > body / 2
        assert out[len(out) - 3 :].max > body / 2

    def test_an_unremovable_rewrite_keeps_the_original_track(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        track = _track(tmp_path / "t.mp3", lead_ms=2000, tone_ms=1500, tail_ms=2000)
        before = track.read_bytes()
        (tmp_path / ".t.mp3.trim").mkdir()

        with caplog.at_level(logging.WARNING):
            EdgeTrim().apply(track)

        assert track.read_bytes() == before
        assert any("t.mp3" in r.getMessage() for r in caplog.records)

    def test_leaves_an_undecodable_track_for_playback_to_skip(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        track = tmp_path / "t.mp3"
        track.write_bytes(b"not audio")

        with caplog.at_level(logging.WARNING):
            EdgeTrim().apply(track, gain_db=4.0)

        assert track.read_bytes() == b"not audio"
        assert any(
            "could not decode t.mp3" in r.getMessage() and "+4.0 dB" in r.getMessage()
            for r in caplog.records
        )

    def test_an_encoder_failure_keeps_the_original_track(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        track = _track(tmp_path / "t.mp3", lead_ms=2000, tone_ms=1500, tail_ms=2000)
        before = track.read_bytes()

        def _fail(self: AudioSegment, out_f: str, **_: object) -> object:
            Path(out_f).write_bytes(b"partial")
            raise CouldntEncodeError("ffmpeg could not encode")

        monkeypatch.setattr(AudioSegment, "export", _fail)

        with caplog.at_level(logging.WARNING):
            EdgeTrim().apply(track, gain_db=-3.0)

        assert track.read_bytes() == before
        assert list(tmp_path.iterdir()) == [track]
        assert any(
            "could not re-encode t.mp3" in r.getMessage()
            and "-3.0 dB" in r.getMessage()
            for r in caplog.records
        )

    def test_a_failed_replace_keeps_the_original_and_removes_the_rewrite(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        track = _track(tmp_path / "t.mp3", lead_ms=2000, tone_ms=1500, tail_ms=2000)
        before = track.read_bytes()

        def _refuse(*_: object) -> None:
            raise PermissionError("read-only directory")

        monkeypatch.setattr(
            "punt_vox.daemon.programs.edge_trim.shutil.copymode", _refuse
        )

        with caplog.at_level(logging.WARNING):
            EdgeTrim().apply(track)

        assert track.read_bytes() == before
        assert list(tmp_path.iterdir()) == [track]
        assert any("could not replace t.mp3" in r.getMessage() for r in caplog.records)

    def test_edges_that_overlap_keep_the_original_track(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        track = _track(tmp_path / "t.mp3", lead_ms=500, tone_ms=5, tail_ms=495)
        before = track.read_bytes()

        def _past_middle(*_: object) -> int:
            return 600

        monkeypatch.setattr(EdgeTrim, "_silent_ms", _past_middle)

        EdgeTrim().apply(track)

        assert track.read_bytes() == before

    def test_a_trimmed_track_keeps_its_permissions(self, tmp_path: Path) -> None:
        track = _track(tmp_path / "t.mp3", lead_ms=2000, tone_ms=1500, tail_ms=2000)
        track.chmod(0o600)
        old_umask = os.umask(0o022)
        try:
            EdgeTrim().apply(track)
        finally:
            os.umask(old_umask)

        assert stat.S_IMODE(track.stat().st_mode) == 0o600
