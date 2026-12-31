"""Tests for ``TransportRow`` -- the drawn controls and settings of playback."""

from __future__ import annotations

import itertools
from dataclasses import replace
from typing import Literal, cast

import pytest

from punt_vox.core.types.programs.playback_settings import PlaybackSettings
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
from punt_vox.daemon.music_player.window_look import PALETTES, Palette, WindowLook
from punt_vox.daemon.music_player.window_size import WindowSize
from punt_vox.daemon.programs.album_id import AlbumId

from . import design

_SOURCE = PlayingSource("night-drive", "Night Drive", AlbumId("aa11bb"))
_ICONS = TransportIcons(DesignCanvas(design.ENLARGED), PALETTES["dark"], middle=100)
# What works in every state while each setting is as a new user has it.
_SETTINGS = ["shuffle_on", "repeat_on", "normal_speed", "faster"]


def _playing(index: int, of: int) -> PlayerView:
    now = NowPlaying(index=index, of=of)
    return PlayerView(PlayerMode.PLAYING, _SOURCE, now, has_next=index < of)


def _paused(index: int, of: int) -> PlayerView:
    return replace(_playing(index, of), mode=PlayerMode.PAUSED)


def _set(
    view: PlayerView, *, shuffle: bool = False, repeat: bool = False, speed: float = 1.0
) -> PlayerView:
    return replace(view, settings=PlaybackSettings(shuffle, repeat, speed))


def _controls(view: PlayerView) -> list[object]:
    """Return the ids of the controls a click works on."""
    regions = TransportRow(view, design.LOOK).to_dict()["regions"]
    assert isinstance(regions, list)
    return [region["id"] for region in regions]


def _texts(view: PlayerView) -> dict[object, object]:
    """Return the colour of each text that is drawn."""
    row = TransportRow(view, design.LOOK).to_dict()
    return {c["text"]: c["color"] for c in design.commands(row) if c["cmd"] == "text"}


def _settings_colors(view: PlayerView, palette: Palette) -> list[object]:
    """Return the colours of shuffle, repeat, the minus and the plus."""
    row = TransportRow(view, WindowLook(design.SIZE, palette)).to_dict()
    shapes = [c for c in design.commands(row) if c["cmd"] != "text"]
    drawn = shapes[-11:]
    parts = drawn[:4], drawn[4:8], drawn[8:9], drawn[9:]
    colors = [{shape["color"] for shape in part} for part in parts]
    assert all(len(color) == 1 for color in colors)
    return [color.pop() for color in colors]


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


def test_playing_offers_every_control() -> None:
    transport = ["prev", "back", "pause", "forward", "next"]
    assert _controls(_playing(2, 3)) == [*transport, *_SETTINGS]


def test_paused_offers_resume_where_playing_offers_pause() -> None:
    transport = ["prev", "back", "resume", "forward", "next"]
    assert _controls(_paused(2, 3)) == [*transport, *_SETTINGS]


@pytest.mark.parametrize("view", [_playing(1, 3), _paused(1, 3), _playing(1, 1)])
def test_previous_works_on_the_first_track(view: PlayerView) -> None:
    # On the first track it starts the track again, so it is never a dead button.
    assert "prev" in _controls(view)


@pytest.mark.parametrize("view", [_playing(1, 3), _paused(1, 3)])
@pytest.mark.parametrize("index", [1, 2, 3])
@pytest.mark.parametrize("has_next", [True, False])
def test_next_works_exactly_when_voxd_says_a_track_follows(
    view: PlayerView, index: int, *, has_next: bool
) -> None:
    # Shuffle and repeat decide that, so the place in the album does not.
    placed = replace(view, now_playing=NowPlaying(index, 3), has_next=has_next)
    assert ("next" in _controls(placed)) == has_next


def test_only_the_settings_work_while_nothing_plays() -> None:
    assert _controls(PlayerView.idle()) == _SETTINGS


@pytest.mark.parametrize("view", [PlayerView.idle(), _playing(2, 3), _paused(2, 3)])
class TestSettings:
    """Shuffle, repeat and the speed look and work alike in every state."""

    def test_a_click_on_a_switch_asks_for_the_other_position(
        self, view: PlayerView
    ) -> None:
        both = _set(view, shuffle=True, repeat=True)

        assert {"shuffle_on", "repeat_on"} <= set(_controls(view))
        assert {"shuffle_off", "repeat_off"} <= set(_controls(both))
        assert not {"shuffle_on", "repeat_on"} & set(_controls(both))

    @pytest.mark.parametrize("theme", ["dark", "light"])
    def test_a_switch_is_in_the_text_colour_only_while_it_is_on(
        self, view: PlayerView, theme: Literal["dark", "light"]
    ) -> None:
        palette = PALETTES[theme]
        shuffled, repeated = _set(view, shuffle=True), _set(view, repeat=True)

        assert _settings_colors(view, palette)[:2] == [palette.quiet, palette.quiet]
        assert _settings_colors(shuffled, palette)[:2] == [palette.ink, palette.quiet]
        assert _settings_colors(repeated, palette)[:2] == [palette.quiet, palette.ink]

    @pytest.mark.parametrize(
        ("speed", "shown"),
        [
            (1.0, "1.0x"),
            (1.05, "1.05x"),
            (1.1, "1.1x"),
            (1.25, "1.25x"),
            (1.3, "1.3x"),
            (1.5, "1.5x"),
        ],
    )
    def test_the_speed_is_grey_only_at_the_normal_one(
        self, view: PlayerView, speed: float, shown: str
    ) -> None:
        palette = PALETTES["dark"]
        color = palette.detail if speed == 1.0 else palette.ink
        assert _texts(_set(view, speed=speed))[shown] == color

    @pytest.mark.parametrize("theme", ["dark", "light"])
    @pytest.mark.parametrize(
        ("speed", "signs"),
        [(1.0, ["faster"]), (1.25, ["slower", "faster"]), (1.5, ["slower"])],
    )
    def test_a_sign_with_no_speed_beyond_it_is_faint_and_takes_no_click(
        self,
        view: PlayerView,
        speed: float,
        signs: list[str],
        theme: Literal["dark", "light"],
    ) -> None:
        palette, changed = PALETTES[theme], _set(view, speed=speed)

        clicked = [c for c in _controls(changed) if c in ("slower", "faster")]
        assert clicked == signs
        assert _settings_colors(changed, palette)[2:] == [
            palette.quiet if sign in signs else palette.faint
            for sign in ("slower", "faster")
        ]
        assert "normal_speed" in _controls(changed)


@pytest.mark.parametrize(
    "view",
    [
        PlayerView.idle(),
        *(make(i, 3) for make in (_playing, _paused) for i in (1, 2, 3)),
        PlayerView(PlayerMode.PLAYING, _SOURCE, None, unlisted=True, has_next=True),
        *(replace(make(2, 3), can_skip=False) for make in (_playing, _paused)),
    ],
)
def test_a_control_is_bright_exactly_when_a_click_on_it_works(view: PlayerView) -> None:
    row, white = TransportRow(view, design.LOOK).to_dict(), "#FFFFFF"
    previous, play, following = design.transport(row)
    texts = _texts(view)
    bright = {
        "prev": previous[0]["color"] == white,
        "back": texts["-10s"] == white,
        "play": play[0]["color"] == white,
        "forward": texts["+10s"] == white,
        "next": following[0]["color"] == white,
    }
    works = {
        "play" if control in ("pause", "resume") else control
        for control in _controls(view)
        if control not in _SETTINGS
    }

    assert {control for control, is_bright in bright.items() if is_bright} == works


def test_no_state_offers_a_stop_control() -> None:
    views = (PlayerView.idle(), _playing(2, 3), _paused(2, 3))
    assert all("stop" not in _controls(view) for view in views)


def _shapes_only(view: PlayerView) -> list[dict[str, object]]:
    """Return what is drawn beside the play button, whose sign changes."""
    row = TransportRow(view, design.LOOK).to_dict()
    _, play, _ = design.transport(row)
    return _without_color([c for c in design.commands(row) if c not in play])


def test_nothing_moves_in_any_state() -> None:
    views = (
        PlayerView.idle(),
        _playing(1, 3),
        _paused(3, 3),
        _set(_playing(1, 3), shuffle=True, repeat=True),
    )
    rows = [TransportRow(view, design.LOOK).to_dict() for view in views]

    assert len({(row["width"], row["height"]) for row in rows}) == 1
    assert len({frozenset(_outline(view)) for view in views}) == 1
    assert len(_outline(PlayerView.idle())) == 1
    assert all(_shapes_only(view) == _shapes_only(views[0]) for view in views)


@pytest.mark.parametrize("text_scale", [1.0, design.ENLARGED, 2.0])
@pytest.mark.parametrize("width", [0, 400, 507, 688, 2000])
def test_every_region_lies_inside_the_drawing_and_none_overlap(
    text_scale: float, width: int
) -> None:
    look = WindowLook(WindowSize(text_scale, width))
    row = TransportRow(_set(_playing(2, 3), speed=1.25), look).to_dict()
    regions = cast("list[dict[str, list[float]]]", row["regions"])
    boxes = [(*region["min"], *region["max"]) for region in regions]

    assert len(boxes) == 10
    assert all(
        0 <= left < right <= cast("int", row["width"])
        and 0 <= top < bottom <= cast("int", row["height"])
        for left, top, right, bottom in boxes
    )
    slack = 0.01
    assert all(
        one[2] <= other[0] + slack
        or other[2] <= one[0] + slack
        or one[3] <= other[1] + slack
        or other[3] <= one[1] + slack
        for one, other in itertools.combinations(boxes, 2)
    )


@pytest.mark.parametrize("text_scale", [1.0, 2.0])
@pytest.mark.parametrize("width", [0, 346, 400, 507, 688])
def test_there_is_a_clear_gap_between_the_controls_at_every_width(
    text_scale: float, width: int
) -> None:
    size = WindowSize(text_scale, width)
    row = TransportRow(_playing(2, 3), WindowLook(size)).to_dict()

    previous, play, following = (
        design.box(control, enlarged=text_scale)
        for control in design.transport(row, enlarged=text_scale)
    )

    assert previous[0] >= 0
    assert play[0] - previous[2] >= 8
    assert following[0] - play[2] >= 8
    assert following[2] <= ControlsPlace(size).width


@pytest.mark.parametrize("text_scale", [1.0, 2.0])
@pytest.mark.parametrize(("index", "count"), [(2, 3), (3, 2)])
def test_in_the_narrowest_window_a_click_area_ends_halfway_to_its_neighbour(
    text_scale: float, index: int, count: int
) -> None:
    size = WindowSize(text_scale, width=0)
    place = ControlsPlace(size)
    icons = TransportIcons(
        place.controls_canvas, PALETTES["dark"], place.middle, place.icons
    )
    previous, play, following = (
        place.previous + icons.step / 2,
        place.play + icons.button / 2,
        place.following + icons.step / 2,
    )
    ends = [0, (previous + play) / 2, (play + following) / 2, place.width]

    regions = TransportRow(_playing(index, 3), WindowLook(size)).to_dict()["regions"]

    assert size.room == 220
    assert isinstance(regions, list)
    edges = {
        region["id"]: design.box([region], enlarged=text_scale) for region in regions
    }
    # On the last track next takes no click, and pause does not take its place.
    works = ["prev", "pause", "next"][:count]
    assert [c for c in edges if c in ("prev", "pause", "next")] == works
    assert [(edges[control][0], edges[control][2]) for control in works] == [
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
    "idle": PlayerView.idle(),
    "playing": _playing(2, 3),
}


@pytest.mark.parametrize("state", _VIEWS)
def test_every_control_stands_where_the_design_has_it(state: str) -> None:
    view, place = _VIEWS[state], design.PLACE
    row = TransportRow(view, design.LOOK).to_dict()
    above = cast("int", ProgressBar(ControlsPlace(design.SIZE)).to_dict()["height"])
    top = above + design.GAP
    previous, play, following = design.transport(row)

    assert design.box(previous, top) == pytest.approx(place.previous, abs=0.5)
    assert design.box(play, top) == pytest.approx(place.play, abs=0.5)
    assert design.box(following, top) == pytest.approx(place.following, abs=0.5)
    bottom = (top + cast("int", row["height"])) * design.ENLARGED
    assert bottom == pytest.approx(place.height, abs=1)


@pytest.mark.parametrize("state", _VIEWS)
def test_the_texts_stand_where_the_design_has_them(state: str) -> None:
    row, place = TransportRow(_VIEWS[state], design.LOOK).to_dict(), design.PLACE
    above = cast("int", ProgressBar(ControlsPlace(design.SIZE)).to_dict()["height"])
    drawn = {
        c["text"]: design.corner(c, above + design.GAP)
        for c in design.commands(row)
        if c["cmd"] == "text"
    }

    assert list(drawn) == ["-10s", "+10s", "1.0x"]
    # "1.0x" is 31.7 pixels wide at the size of the design.
    left, top = drawn["1.0x"]
    assert (left + 31.7 / 2, top) == pytest.approx(place.speed, abs=0.5)
    # The skips are text of the same height, around the line of the play button.
    lower = place.speed[1] - 182 + 108
    assert [drawn[skip][1] for skip in ("-10s", "+10s")] == pytest.approx(
        [lower, lower], abs=0.5
    )


def test_every_control_works_for_a_track_that_left_its_album() -> None:
    # Next then goes to the track after the place where the lost one stood.
    view = PlayerView(PlayerMode.PLAYING, _SOURCE, None, unlisted=True, has_next=True)
    transport = ["prev", "back", "pause", "forward", "next"]

    assert _controls(view) == [*transport, *_SETTINGS]


def test_only_the_skips_stop_working_while_mpv_is_started_again() -> None:
    playing, paused = (
        replace(make(2, 3), can_skip=False) for make in (_playing, _paused)
    )
    assert _controls(playing) == ["prev", "pause", "next", *_SETTINGS]
    assert _controls(paused) == ["prev", "resume", "next", *_SETTINGS]


def test_a_source_mpv_cannot_sound_has_the_controls_of_the_idle_window() -> None:
    # In the middle of an album, so that next would work if mpv did.
    stopped = replace(_playing(2, 3), mode=PlayerMode.STOPPED)

    assert (
        TransportRow(stopped, design.LOOK).to_dict()
        == TransportRow(PlayerView.idle(), design.LOOK).to_dict()
    )
