"""Tests for ``PlayerHeader`` -- the lines, the bar, the controls and the cover."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.core.types.programs.playback_fault import (
    PlaybackFault,
    PlaybackFaultKind,
)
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

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.types.programs import ProgramStatus
    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]

_SOURCE = PlayingSource("night-drive", "Night Drive", AlbumId("aa11bb"))
_PLAYING = PlayerView(PlayerMode.PLAYING, _SOURCE, NowPlaying(index=2, of=3))
_COVER = Path("/covers/night-drive.png")
_TRACK = TrackDetails("Dreamwave", duration_ms=195_000)
_ROWS = ["music.now.album", "music.now.position", "music.progress", "music.transport"]


def _fault(kind: PlaybackFaultKind) -> PlaybackFault:
    return PlaybackFault(part_index=2, reason="no sound", kind=kind)


def _header(
    view: PlayerView,
    track: TrackDetails | None = None,
    look: WindowLook = design.LOOK,
) -> dict[str, object]:
    [header] = PlayerHeader(view, (), track, now=100.0, look=look).elements()
    return header


def _halves(header: dict[str, object]) -> list[dict[str, object]]:
    """Return the square and the group beside it."""
    return cast("list[dict[str, object]]", header["children"])


def _times(view: PlayerView) -> list[tuple[object, object]]:
    """Return the two times under the bar, each with its color."""
    bar = design.find([_header(view, _TRACK)], "music.progress")
    return [(c["text"], c["color"]) for c in design.commands(bar) if c["cmd"] == "text"]


def test_a_cover_stands_left_of_the_title_and_the_controls() -> None:
    covered = replace(_PLAYING, source=replace(_SOURCE, cover=_COVER))

    header = _header(covered)
    cover, beside = _halves(header)
    rows = cast("list[dict[str, object]]", beside["children"])

    assert (header["layout"], beside["layout"]) == ("columns", "rows")
    assert (cover["kind"], cover["path"]) == ("image", str(_COVER))
    # 204 units of lux, the most that fit in 300 pixels at the design's text size.
    assert (cover["width"], cover["height"]) == (299, 299)
    assert [e["id"] for e in rows] == _ROWS


def _places(header: dict[str, object], text_scale: float) -> list[object]:
    """Return what decides where everything stands: each element's kind and size."""
    square, beside = _halves(header)
    rows = cast("list[dict[str, object]]", beside["children"])
    # The size of an image is in pixels, and that of a drawing in units of lux.
    enlarged = text_scale if square["kind"] == "draw" else 1
    side = round(cast("int", square["width"]) * enlarged)
    assert square["width"] == square["height"]
    return [
        side,
        header["layout"],
        *((e["id"], e["kind"], e.get("width"), e.get("height")) for e in rows),
        _shape_boxes(rows[-1]),
    ]


def _shape_boxes(controls: dict[str, object]) -> tuple[object, ...]:
    """Return the places of Previous, the play button and Next."""
    shapes = [c for c in design.commands(controls) if c["cmd"] != "text"]
    return tuple(design.box(part) for part in (shapes[:2], shapes[2:3], shapes[-2:]))


@pytest.mark.parametrize("width", [0, 346, 507, 688, 1000])
@pytest.mark.parametrize("text_scale", [1.0, 12.5 / 10.5, design.ENLARGED, 2.0])
def test_everything_stands_at_the_same_place_in_the_three_states(
    text_scale: float, width: int
) -> None:
    look = WindowLook(WindowSize(text_scale, width))
    covered = replace(_PLAYING, source=replace(_SOURCE, cover=_COVER))

    cover, no_cover, idle = (
        _places(_header(view, track, look), text_scale)
        for view, track in (
            (covered, _TRACK),
            (_PLAYING, _TRACK),
            (PlayerView.idle(), None),
        )
    )

    assert cover == no_cover == idle


def test_a_track_whose_position_is_not_read_yet_shows_its_length() -> None:
    # Between two tracks mpv has no file for a moment, and so no position.
    assert _PLAYING.position is None
    assert _times(_PLAYING) == [("0:00", "#9A9A9A"), ("3:15", "#9A9A9A")]


@pytest.mark.parametrize(
    ("warning", "fault"),
    [
        ("Settings not saved; a restart may undo the change.", None),
        (None, _fault(PlaybackFaultKind.ALBUM_UNREADABLE)),
    ],
    ids=["settings-not-saved", "album-unreadable"],
)
def test_a_warning_that_leaves_the_track_alone_leaves_the_bar_alone(
    playing_of: PlayingFactory,
    album_of: AlbumFactory,
    warning: str | None,
    fault: PlaybackFault | None,
) -> None:
    album = album_of("aa11bb")
    status = replace(
        playing_of(album, 2, 3), settings_warning=warning, playback_error=fault
    )
    view = PlayerView.idle().following(status, (album,))
    assert view.trouble
    assert _times(view) == [("0:00", "#9A9A9A"), ("3:15", "#9A9A9A")]


@pytest.mark.parametrize(
    "kind", [PlaybackFaultKind.PLAYER_CRASH, PlaybackFaultKind.TRACK_ERROR]
)
def test_with_nothing_to_play_the_track_the_times_stay_dim(
    playing_of: PlayingFactory, album_of: AlbumFactory, kind: PlaybackFaultKind
) -> None:
    # Nobody knows then how far the track is.
    album = album_of("aa11bb")
    status = replace(playing_of(album, 2, 3), playback_error=_fault(kind))
    view = PlayerView.idle().following(status, (album,))
    assert _times(view) == [("0:00", "#4A4A4A")] * 2


def test_a_position_that_was_read_is_shown() -> None:
    read = PlaybackPosition(65_000, 195_000, advancing=False, measured_at=100.0)
    assert _times(replace(_PLAYING, position=read))[0][0] == "1:05"
