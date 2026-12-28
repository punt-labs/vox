"""Tests for ``TransportRow`` -- the drawn previous, play/pause and next controls."""

from __future__ import annotations

import itertools
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player.controls_place import ControlsPlace
from punt_vox.daemon.music_player.design_canvas import DesignCanvas
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)
from punt_vox.daemon.music_player.progress_bar import ProgressBar
from punt_vox.daemon.music_player.transport_row import (
    TransportIcons,
    TransportRow,
)
from punt_vox.daemon.music_player.window_look import PALETTES, WindowLook
from punt_vox.daemon.music_player.window_size import WindowSize
from punt_vox.daemon.programs.album_id import AlbumId

from . import design

_SOURCE = PlayingSource("night-drive", "Night Drive", AlbumId("aa11bb"))
_COVERED = replace(_SOURCE, cover=Path("/covers/night-drive.png"))
_ICONS = TransportIcons(DesignCanvas(design.ENLARGED), PALETTES["dark"], middle=100)


def _playing(index: int, of: int) -> PlayerView:
    return PlayerView(PlayerMode.PLAYING, _SOURCE, NowPlaying(index=index, of=of))


def _paused(index: int, of: int) -> PlayerView:
    return PlayerView(PlayerMode.PAUSED, _SOURCE, NowPlaying(index=index, of=of))


def _controls(view: PlayerView) -> list[object]:
    """Return the ids of the controls a click works on."""
    regions = TransportRow(view, design.LOOK).to_dict()["regions"]
    assert isinstance(regions, list)
    return [region["id"] for region in regions]


def _outline(view: PlayerView) -> set[tuple[object, ...]]:
    """Return every filled square the size of the play button, by its corners."""
    commands = TransportRow(view, design.LOOK).to_dict()["commands"]
    assert isinstance(commands, list)
    return {
        (*command["min"], *command["max"])
        for command in commands
        if command["cmd"] == "rect" and command["max"][0] - command["min"][0] > 30
    }


def test_the_controls_are_one_drawing_that_publishes_the_clicked_control() -> None:
    row = TransportRow(_playing(2, 3), design.LOOK).to_dict()

    assert (row["kind"], row["id"]) == ("draw", "music.transport")
    assert row["handlers"] == [
        {
            "event": "click",
            "factory": "noop",
            "wrap": [{"decorator": "publish", "topics": ["music.control"]}],
        }
    ]


def test_playing_offers_previous_pause_and_next() -> None:
    assert _controls(_playing(2, 3)) == ["prev", "pause", "next"]


def test_paused_offers_resume_where_playing_offers_pause() -> None:
    assert _controls(_paused(2, 3)) == ["prev", "resume", "next"]


@pytest.mark.parametrize("view", [_playing(1, 3), _paused(1, 3), _playing(1, 1)])
def test_previous_works_on_the_first_track(view: PlayerView) -> None:
    # On the first track it starts the track again, so it is never a dead button.
    assert "prev" in _controls(view)


@pytest.mark.parametrize("view", [_playing(3, 3), _paused(3, 3)])
def test_next_does_nothing_on_the_last_track(view: PlayerView) -> None:
    assert "next" not in _controls(view)


def test_next_is_enabled_again_when_a_part_lands() -> None:
    assert "next" not in _controls(_playing(3, 3))
    assert "next" in _controls(_playing(3, 4))


def test_nothing_works_while_nothing_plays() -> None:
    assert _controls(PlayerView.idle()) == []


@pytest.mark.parametrize(
    "view",
    [
        PlayerView.idle(),
        *(make(i, 3) for make in (_playing, _paused) for i in (1, 2, 3)),
        PlayerView(PlayerMode.PLAYING, _SOURCE, None, unlisted=True),
    ],
)
def test_a_control_is_bright_exactly_when_a_click_on_it_works(view: PlayerView) -> None:
    middles = {"prev": 188, "pause": 325, "resume": 325, "next": 462}
    white = [
        design.box([shape])
        for shape in design.commands(TransportRow(view, design.LOOK).to_dict())
        if shape["color"] == "#FFFFFF"
    ]
    bright = {
        middle
        for middle in middles.values()
        if any(left - 12 <= middle <= right + 12 for left, _, right, _ in white)
    }

    assert bright == {middles[str(control)] for control in _controls(view)}


def test_no_state_offers_a_stop_control() -> None:
    views = (PlayerView.idle(), _playing(2, 3), _paused(2, 3))
    assert all("stop" not in _controls(view) for view in views)


def test_the_play_button_and_the_drawing_keep_their_place_in_every_state() -> None:
    views = (PlayerView.idle(), _playing(1, 3), _paused(3, 3))
    rows = [TransportRow(view, design.LOOK).to_dict() for view in views]

    assert len({(row["width"], row["height"]) for row in rows}) == 1
    assert len({frozenset(_outline(view)) for view in views}) == 1
    assert len(_outline(PlayerView.idle())) == 1


def test_every_region_lies_inside_the_drawing_and_none_overlap() -> None:
    row = TransportRow(_playing(2, 3), design.LOOK).to_dict()
    regions = row["regions"]
    assert isinstance(regions, list)
    edges = [(region["min"][0], region["max"][0]) for region in regions]

    assert all(0 <= low < high <= cast("int", row["width"]) for low, high in edges)
    assert all(first[1] <= second[0] for first, second in itertools.pairwise(edges))
    assert all(region["min"][1] >= 0 for region in regions)
    assert all(region["max"][1] <= cast("int", row["height"]) for region in regions)


@pytest.mark.parametrize("text_scale", [1.0, 2.0])
@pytest.mark.parametrize("width", [0, 346, 400, 507, 688])
@pytest.mark.parametrize("cover", [None, _COVERED.cover])
def test_there_is_a_clear_gap_between_the_controls_at_every_width(
    text_scale: float, width: int, cover: Path | None
) -> None:
    view = replace(_playing(2, 3), source=replace(_SOURCE, cover=cover))
    size = WindowSize(text_scale, width)
    commands = design.commands(TransportRow(view, WindowLook(size)).to_dict())
    shapes = [c for c in commands if c["cmd"] != "text"]

    previous, play, following = (
        design.box(control, enlarged=text_scale)
        for control in (shapes[:2], shapes[2:-2], shapes[-2:])
    )

    assert previous[0] >= 0
    assert play[0] - previous[2] >= 8
    assert following[0] - play[2] >= 8
    assert following[2] <= ControlsPlace.of(view, size).width


@pytest.mark.parametrize("text_scale", [1.0, 2.0])
@pytest.mark.parametrize(("index", "count"), [(2, 3), (3, 2)])
def test_in_the_narrowest_window_a_click_area_ends_halfway_to_its_neighbour(
    text_scale: float, index: int, count: int
) -> None:
    view = replace(_playing(index, 3), source=_COVERED)
    size = WindowSize(text_scale, width=0)
    place = ControlsPlace.of(view, size)
    icons = TransportIcons(
        place.controls_canvas, PALETTES["dark"], place.middle, place.icons
    )
    previous, play, following = (
        place.previous + icons.step / 2,
        place.play + icons.button / 2,
        place.following + icons.step / 2,
    )
    ends = [0, (previous + play) / 2, (play + following) / 2, place.width]

    regions = TransportRow(view, WindowLook(size)).to_dict()["regions"]

    assert size.room == 220
    assert isinstance(regions, list)
    edges = [design.box([region], enlarged=text_scale) for region in regions]
    # On the last track next takes no click, and pause does not take its place.
    assert len(edges) == count
    assert [(left, right) for left, _, right, _ in edges] == [
        pytest.approx(pair, abs=0.01) for pair in itertools.pairwise(ends)
    ][:count]


def _without_color(commands: list[dict[str, object]]) -> list[dict[str, object]]:
    return [{k: v for k, v in c.items() if k != "color"} for c in commands]


def test_a_disabled_step_keeps_its_shape_and_loses_its_contrast() -> None:
    for step in (_ICONS.previous, _ICONS.next):
        enabled, disabled = step(10, enabled=True), step(10, enabled=False)
        assert _without_color(enabled) == _without_color(disabled)
        assert {c["color"] for c in enabled} == {"#FFFFFF"}
        assert {c["color"] for c in disabled} == {"#4A4A4A"}


def _x(triangle: dict[str, object], corner: str) -> float:
    point = triangle[corner]
    assert isinstance(point, list)
    return float(point[0])


def test_previous_points_left_and_next_points_right() -> None:
    back = next(c for c in _ICONS.previous(10, enabled=True) if c["cmd"] == "triangle")
    ahead = next(c for c in _ICONS.next(10, enabled=True) if c["cmd"] == "triangle")

    assert _x(back, "p3") < _x(back, "p1")
    assert _x(ahead, "p3") > _x(ahead, "p1")


def test_play_and_pause_share_one_square_that_is_bold_only_when_it_works() -> None:
    pause = _ICONS.pause(10)[0]
    play = _ICONS.play(10, enabled=True)[0]
    off = _ICONS.play(10, enabled=False)[0]

    assert pause == play
    assert (off["min"], off["max"]) == (pause["min"], pause["max"])
    assert off["color"] != pause["color"]


_VIEWS = {
    "idle": (PlayerView.idle(), design.WIDE),
    "playing": (_playing(2, 3), design.WIDE),
    "covered": (replace(_playing(2, 3), source=_COVERED), design.BESIDE_COVER),
}


@pytest.mark.parametrize("state", _VIEWS)
def test_every_control_stands_where_the_design_has_it(state: str) -> None:
    view, place = _VIEWS[state]
    row = TransportRow(view, design.LOOK).to_dict()
    above = cast(
        "int", ProgressBar(ControlsPlace.of(view, design.SIZE)).to_dict()["height"]
    )
    top = above + design.GAP
    shapes = [c for c in design.commands(row) if c["cmd"] != "text"]

    assert design.box(shapes[:2], top) == pytest.approx(place.previous, abs=0.5)
    assert design.box(shapes[2:-2], top) == pytest.approx(place.play, abs=0.5)
    assert design.box(shapes[-2:], top) == pytest.approx(place.following, abs=0.5)
    bottom = (top + cast("int", row["height"])) * design.ENLARGED
    assert bottom == pytest.approx(place.height, abs=1)


@pytest.mark.parametrize("state", _VIEWS)
def test_the_speed_stands_where_the_design_has_it_and_cannot_be_clicked(
    state: str,
) -> None:
    view, place = _VIEWS[state]
    row = TransportRow(view, design.LOOK).to_dict()
    above = cast(
        "int", ProgressBar(ControlsPlace.of(view, design.SIZE)).to_dict()["height"]
    )
    (speed,) = [c for c in design.commands(row) if c["cmd"] == "text"]
    left, top = design.corner(speed, above + design.GAP)

    assert (speed["text"], speed["color"]) == ("1.0x", "#9A9A9A")
    # "1.0x" is 31.7 pixels wide at the size of the design.
    assert (left + 31.7 / 2, top) == pytest.approx(place.speed, abs=0.5)
    assert "speed" not in str(row["regions"])


@pytest.mark.parametrize("state", _VIEWS)
def test_a_control_that_does_not_exist_yet_draws_nothing_and_takes_no_click(
    state: str,
) -> None:
    # Its place is kept: back and ahead ten seconds are beside the play button.
    view, place = _VIEWS[state]
    row = TransportRow(view, design.LOOK).to_dict()
    kept = [
        (place.previous[2] + 20, place.play[0] - 10),
        (place.play[2] + 10, place.following[0] - 20),
    ]
    regions = cast("list[dict[str, object]]", row["regions"])
    shapes = [c for c in design.commands(row) if c["cmd"] != "text"]
    taken = [design.box([item]) for item in [*shapes, *regions]]

    assert all(
        right <= left_free or left >= right_free
        for left, _, right, _ in taken
        for left_free, right_free in kept
    )


def test_every_control_works_for_a_track_that_left_its_album() -> None:
    # Next then starts the album's first track, wherever the track once stood.
    view = PlayerView(PlayerMode.PLAYING, _SOURCE, None, unlisted=True)

    assert _controls(view) == ["prev", "pause", "next"]


def test_a_source_mpv_cannot_sound_has_the_controls_of_the_idle_window() -> None:
    # In the middle of an album, so that next would work if mpv did.
    stopped = replace(_playing(2, 3), mode=PlayerMode.STOPPED)

    assert (
        TransportRow(stopped, design.LOOK).to_dict()
        == TransportRow(PlayerView.idle(), design.LOOK).to_dict()
    )
