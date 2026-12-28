"""Tests for ``PlayerHeader`` -- the lines, the bar, the controls and the cover."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from punt_vox.core.types.programs.playback_position import PlaybackPosition
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player.player_header import PlayerHeader
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)
from punt_vox.daemon.music_player.window_look import WindowLook
from punt_vox.daemon.music_player.window_size import WindowSize
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.track_details import TrackDetails

from . import design

_SOURCE = PlayingSource("night-drive", "Night Drive", AlbumId("aa11bb"))
_PLAYING = PlayerView(PlayerMode.PLAYING, _SOURCE, NowPlaying(index=2, of=3))
_COVER = Path("/covers/night-drive.png")
_TRACK = TrackDetails("Dreamwave", duration_ms=195_000)
_ROWS = ["music.now.album", "music.now.position", "music.progress", "music.transport"]


def _elements(
    view: PlayerView, track: TrackDetails | None = None
) -> list[dict[str, object]]:
    return PlayerHeader(view, (), track, now=100.0, look=design.LOOK).elements()


def _times(view: PlayerView) -> list[tuple[object, object]]:
    """Return the two times under the bar, each with its color."""
    bar = next(e for e in _elements(view, _TRACK) if e["id"] == "music.progress")
    return [(c["text"], c["color"]) for c in design.commands(bar) if c["cmd"] == "text"]


@pytest.mark.parametrize("view", [_PLAYING, PlayerView.idle()])
def test_without_a_cover_there_is_no_empty_square(view: PlayerView) -> None:
    assert [e["id"] for e in _elements(view)] == _ROWS


def test_a_cover_stands_left_of_the_title_and_the_controls() -> None:
    covered = replace(_PLAYING, source=replace(_SOURCE, cover=_COVER))

    [header] = _elements(covered)
    cover, beside = cast("list[dict[str, object]]", header["children"])
    rows = cast("list[dict[str, object]]", beside["children"])

    assert (header["layout"], beside["layout"]) == ("columns", "rows")
    assert (cover["kind"], cover["path"]) == ("image", str(_COVER))
    assert (cover["width"], cover["height"]) == (300, 300)
    assert [e["id"] for e in rows] == _ROWS


@pytest.mark.parametrize(
    ("text_scale", "width", "side"),
    [
        (1.0, 688, 300),
        (12.5 / 10.5, 688, 300),
        (2.0, 688, 300),
        (1.0, 507, 234),
        (2.0, 507, 215),
        (1.0, 400, 181),
        (2.0, 400, 162),
        (1.0, 346, 154),
        (2.0, 346, 135),
        (1.0, 0, 104),
        (2.0, 0, 98),
    ],
)
def test_a_cover_is_a_square_no_wider_than_its_column(
    text_scale: float, width: int, side: int
) -> None:
    # Two columns share the room, less 6 units of lux for each.
    covered = replace(_PLAYING, source=replace(_SOURCE, cover=_COVER))
    size = WindowSize(text_scale, width)

    [header] = PlayerHeader(
        covered, (), None, now=100.0, look=WindowLook(size)
    ).elements()
    cover, _ = cast("list[dict[str, object]]", header["children"])

    assert (cover["width"], cover["height"]) == (side, side)


def test_a_track_whose_position_is_not_read_yet_shows_its_length() -> None:
    # Between two tracks mpv has no file for a moment, and so no position.
    assert _PLAYING.position is None
    assert _times(_PLAYING) == [("0:00", "#9A9A9A"), ("3:15", "#9A9A9A")]


def test_with_mpv_broken_the_times_stay_dim() -> None:
    # Nobody knows then how far the track is.
    broken = replace(_PLAYING, trouble="mpv stopped")
    assert _times(broken) == [("0:00", "#4A4A4A")] * 2


def test_a_position_that_was_read_is_shown() -> None:
    read = PlaybackPosition(65_000, 195_000, advancing=False, measured_at=100.0)
    assert _times(replace(_PLAYING, position=read))[0][0] == "1:05"
