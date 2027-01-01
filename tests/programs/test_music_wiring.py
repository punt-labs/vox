"""Tests for PlaylistMusic: the recipe voxd finishes every generated track with."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from levels import meter
from pydub.generators import Sine

from punt_vox.core.types.track_request import TrackRequest
from punt_vox.daemon._audio import AudioSegment
from punt_vox.daemon.programs.music_wiring import PlaylistMusic

if TYPE_CHECKING:
    from pathlib import Path

TARGET_LUFS = -18.0


@final
class QuietFadingMusicProvider:
    """A MusicProvider double: a quiet tone that fades into a long faint tail."""

    __slots__ = ()

    @property
    def model(self) -> str:
        return "music_test"

    async def generate_track(self, request: TrackRequest, output_path: Path) -> Path:
        body = Sine(440).to_audio_segment(duration=3000, volume=-32.0)
        tail = Sine(440).to_audio_segment(duration=2000, volume=-58.0)
        (body + tail).export(str(output_path), format="mp3", bitrate="128k")
        return output_path


async def test_a_finished_track_plays_at_the_target_with_no_dead_air(
    tmp_path: Path,
) -> None:
    music = PlaylistMusic(QuietFadingMusicProvider()).finished()

    path = await music.generate_track(TrackRequest("calm", 5000), tmp_path / "001.mp3")

    assert abs(meter.loudness(path).integrated_lufs - TARGET_LUFS) <= 1.0
    assert AudioSegment.from_mp3(str(path)).duration_seconds <= 3.2
