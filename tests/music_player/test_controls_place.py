"""Tests for ``ControlsPlace`` -- the bar and the controls fit the window's room."""

from __future__ import annotations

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

# Text sizes with the width of the column beside the cover, as measured in lux: its
# default, two others, and the one of the design.
_COLUMN = {1.0: 325, 12.5 / 10.5: 322, design.ENLARGED: 316, 20 / 10.5: 308}


def _bar(scale: float) -> dict[str, object]:
    return ProgressBar(ControlsPlace(WindowSize(scale))).to_dict()


def _across(box: tuple[float, ...], shift: float) -> tuple[float, ...]:
    """Return ``box`` moved to the right by ``shift``."""
    left, top, right, bottom = box
    return left + shift, top, right + shift, bottom


@pytest.mark.parametrize("scale", _COLUMN)
class TestEveryTextSize:
    """What a drawing measures on the screen is its own size times the text's."""

    def test_the_bar_fills_the_width(self, scale: float) -> None:
        drawing, place = _bar(scale), design.PLACE
        bar, *times = design.commands(drawing)

        width = _COLUMN[scale] - 4  # in the design it ends 4 short of the column
        left, top, _, bottom = place.bar
        assert design.box([bar], enlarged=scale) == pytest.approx(
            (left, top, width, bottom), abs=0.5
        )
        _, right = (design.corner(time, enlarged=scale)[0] for time in times)
        # "0:00" is 37 pixels wide at the size of the design.
        end = right + 37 * scale / design.ENLARGED
        assert width - end == pytest.approx(place.bar[2] - place.times[1], abs=0.5)
        assert width <= cast("int", drawing["width"]) * scale < width + scale

    def test_the_controls_keep_their_size_and_height_and_reach_the_ends(
        self, scale: float
    ) -> None:
        place = design.PLACE
        top = cast("int", _bar(scale)["height"]) + design.GAP
        row = design.commands(
            TransportRow(_PLAYING, WindowLook(WindowSize(scale))).to_dict()
        )
        shapes = [c for c in row if c["cmd"] != "text"]

        wider = _COLUMN[scale] - 4 - place.bar[2]
        for drawn, designed, shift in (
            (shapes[:2], place.previous, 0),
            (shapes[2:-2], place.play, wider / 2),
            (shapes[-2:], place.following, wider),
        ):
            assert design.box(drawn, top, enlarged=scale) == pytest.approx(
                _across(designed, shift), abs=0.5
            )

    def test_the_times_end_above_the_controls(self, scale: float) -> None:
        bar, place = _bar(scale), design.PLACE
        *_, time = design.commands(bar)
        line = 14 * scale  # a line of text at the default size is 14 pixels high

        assert design.corner(time, enlarged=scale)[1] + line <= place.play[1]
        assert (cast("int", bar["height"]) + design.GAP) * scale <= place.play[1]


@pytest.mark.parametrize("text_scale", [1.0, 2.0])
def test_in_the_narrowest_window_the_controls_and_the_speed_stay_in_it(
    text_scale: float,
) -> None:
    place = ControlsPlace(WindowSize(text_scale, width=0))
    middle, _ = place.speed
    half_speed = 16 * text_scale

    # The icon of Next is 22 pixels wide at full size.
    end = place.following + 22 * place.icons
    assert 0 <= place.previous < place.play < place.following < end <= place.width
    assert half_speed <= middle <= place.width - half_speed
