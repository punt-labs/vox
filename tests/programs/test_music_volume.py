"""Tests for MusicVolume: the music volume and the floor it puts on quiet passages."""

from __future__ import annotations

import pytest

from punt_vox.daemon.programs.music_volume import MUSIC_VOLUME, MusicVolume


def test_mpv_volume_is_cubic() -> None:
    assert MusicVolume(60).gain_db == pytest.approx(-13.31, abs=0.01)


def test_full_volume_plays_at_the_file_level() -> None:
    volume = MusicVolume(100)

    assert volume.gain_db == 0.0
    assert volume.silence_floor_dbfs == -50.0


def test_a_quieter_volume_raises_the_silence_floor_in_the_file() -> None:
    assert MusicVolume(60).silence_floor_dbfs == pytest.approx(-36.69, abs=0.01)


def test_the_player_plays_music_at_sixty_percent() -> None:
    assert MUSIC_VOLUME.percent == 60


@pytest.mark.parametrize("percent", [0, 101, -5])
def test_a_volume_outside_one_to_a_hundred_is_refused(percent: int) -> None:
    with pytest.raises(ValueError, match="1 to 100 percent"):
        MusicVolume(percent)
