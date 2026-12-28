"""Tests for ``ControlsPlace`` -- the bar and the controls fit the window's room."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player.controls_place import ControlsPlace
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)
from punt_vox.daemon.music_player.progress_bar import ProgressBar
from punt_vox.daemon.music_player.transport_row import TransportRow
from punt_vox.daemon.music_player.window_look import WindowLook
from punt_vox.daemon.music_player.window_size import WindowSize
from punt_vox.daemon.programs.album_id import AlbumId

from . import design

_SOURCE = PlayingSource("night-drive", "Night Drive", AlbumId("aa11bb"))
_PLAYING = PlayerView(PlayerMode.PLAYING, _SOURCE, NowPlaying(index=2, of=3))
_COVERED = replace(_PLAYING, source=replace(_SOURCE, cover=Path("/covers/a.png")))
_PLACES = {"wide": (_PLAYING, design.WIDE), "covered": (_COVERED, design.BESIDE_COVER)}

# Text sizes with the width of the table and of the column beside a cover, as measured
# in lux: its default, two others, and the one of the design.
_ROOM = {
    1.0: (662, 325),
    12.5 / 10.5: (658, 322),
    design.ENLARGED: (650, 316),
    20 / 10.5: (638, 308),
}


def _bar_width(arrangement: str, scale: float) -> int:
    """Return how wide the bar is to be: in the design it ends 4 short of a column."""
    table, column = _ROOM[scale]
    return table if arrangement == "wide" else column - 4


def _across(box: tuple[float, ...], shift: float) -> tuple[float, ...]:
    """Return ``box`` moved to the right by ``shift``."""
    left, top, right, bottom = box
    return left + shift, top, right + shift, bottom


@pytest.mark.parametrize("scale", _ROOM)
@pytest.mark.parametrize("arrangement", _PLACES)
class TestEveryTextSize:
    """What a drawing measures on the screen is its own size times the text's."""

    def test_the_bar_fills_the_width(self, arrangement: str, scale: float) -> None:
        view, place = _PLACES[arrangement]
        drawing = ProgressBar(ControlsPlace.of(view, WindowSize(scale))).to_dict()
        bar, *times = design.commands(drawing)

        width = _bar_width(arrangement, scale)
        left, top, _, bottom = place.bar
        assert design.box([bar], enlarged=scale) == pytest.approx(
            (left, top, width, bottom), abs=0.5
        )
        _, right = (design.corner(time, enlarged=scale)[0] for time in times)
        # "0:00" is 37 pixels wide at the size of the design.
        end = right + 37 * scale / design.ENLARGED
        assert width - end == pytest.approx(place.bar[2] - place.times[1], abs=0.5)
        assert width <= cast("int", drawing["width"]) * scale < width + scale

    def test_the_controls_keep_their_size_and_height_and_spread_over_the_width(
        self, arrangement: str, scale: float
    ) -> None:
        view, place = _PLACES[arrangement]
        bar = ProgressBar(ControlsPlace.of(view, WindowSize(scale))).to_dict()
        top = cast("int", bar["height"]) + design.GAP
        row = design.commands(
            TransportRow(view, WindowLook(WindowSize(scale))).to_dict()
        )
        shapes = [c for c in row if c["cmd"] != "text"]

        wider = _bar_width(arrangement, scale) - place.bar[2]
        # Across the window the three stay together; beside a cover they reach its ends.
        outer = (wider / 2, wider / 2) if arrangement == "wide" else (0, wider)
        for drawn, designed, shift in (
            (shapes[:2], place.previous, outer[0]),
            (shapes[2:-2], place.play, wider / 2),
            (shapes[-2:], place.following, outer[1]),
        ):
            assert design.box(drawn, top, enlarged=scale) == pytest.approx(
                _across(designed, shift), abs=0.5
            )

    def test_the_times_end_above_the_controls(
        self, arrangement: str, scale: float
    ) -> None:
        view, place = _PLACES[arrangement]
        bar = ProgressBar(ControlsPlace.of(view, WindowSize(scale))).to_dict()
        *_, time = design.commands(bar)
        line = 14 * scale  # a line of text at the default size is 14 pixels high

        assert design.corner(time, enlarged=scale)[1] + line <= place.play[1]
        assert (cast("int", bar["height"]) + design.GAP) * scale <= place.play[1]


@pytest.mark.parametrize("text_scale", [1.0, 2.0])
def test_in_the_narrowest_window_the_controls_stay_in_it_and_the_speed_goes(
    text_scale: float,
) -> None:
    place = ControlsPlace.wide(WindowSize(text_scale, width=0))

    # The icon of Next is 22 pixels wide.
    assert 0 <= place.previous < place.play < place.following <= place.width - 22
    assert not place.has_speed
    assert ControlsPlace.wide(WindowSize(text_scale)).has_speed
