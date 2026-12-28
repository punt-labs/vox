"""Tests for ``TransportRow`` -- the drawn previous, play/pause and next controls."""

from __future__ import annotations

import itertools
from dataclasses import replace

import pytest

from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)
from punt_vox.daemon.music_player.transport_row import (
    TransportIcons,
    TransportRow,
)
from punt_vox.daemon.programs.album_id import AlbumId

_SOURCE = PlayingSource("night-drive", "Night Drive", AlbumId("aa11bb"))
_ICONS = TransportIcons(middle=100)


def _playing(index: int, of: int) -> PlayerView:
    return PlayerView(PlayerMode.PLAYING, _SOURCE, NowPlaying(index=index, of=of))


def _paused(index: int, of: int) -> PlayerView:
    return PlayerView(PlayerMode.PAUSED, _SOURCE, NowPlaying(index=index, of=of))


def _controls(view: PlayerView) -> list[object]:
    """Return the ids of the controls a click works on."""
    regions = TransportRow(view).to_dict()["regions"]
    assert isinstance(regions, list)
    return [region["id"] for region in regions]


def _corners(command: dict[str, object]) -> list[list[float]]:
    """Return the points a drawn shape is given by."""
    points = (command.get(key) for key in ("min", "max", "p1", "p2", "p3"))
    return [point for point in points if isinstance(point, list)]


def _outline(view: PlayerView) -> set[tuple[object, ...]]:
    """Return every filled square the size of the play button, by its corners."""
    commands = TransportRow(view).to_dict()["commands"]
    assert isinstance(commands, list)
    return {
        (*command["min"], *command["max"])
        for command in commands
        if command["cmd"] == "rect" and command["max"][0] - command["min"][0] > 30
    }


def test_the_controls_are_one_drawing_that_publishes_the_clicked_control() -> None:
    row = TransportRow(_playing(2, 3)).to_dict()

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
    commands = TransportRow(view).to_dict()["commands"]
    assert isinstance(commands, list)
    third = TransportRow.WIDTH / 3
    bright = {
        int(min(point[0] for point in _corners(command)) // third)
        for command in commands
        if command["color"] == "#FFFFFF"
    }

    places = {"prev": 0, "pause": 1, "resume": 1, "next": 2}
    assert bright == {places[str(control)] for control in _controls(view)}


def test_no_state_offers_a_stop_control() -> None:
    views = (PlayerView.idle(), _playing(2, 3), _paused(2, 3))
    assert all("stop" not in _controls(view) for view in views)


def test_the_play_button_and_the_drawing_keep_their_place_in_every_state() -> None:
    views = (PlayerView.idle(), _playing(1, 3), _paused(3, 3))
    rows = [TransportRow(view).to_dict() for view in views]

    assert len({(row["width"], row["height"]) for row in rows}) == 1
    assert len({frozenset(_outline(view)) for view in views}) == 1
    assert len(_outline(PlayerView.idle())) == 1


def test_every_region_lies_inside_the_drawing_and_none_overlap() -> None:
    row = TransportRow(_playing(2, 3)).to_dict()
    regions = row["regions"]
    assert isinstance(regions, list)
    edges = [(region["min"][0], region["max"][0]) for region in regions]

    assert all(0 <= low < high <= TransportRow.WIDTH for low, high in edges)
    assert all(first[1] <= second[0] for first, second in itertools.pairwise(edges))
    assert all(region["min"][1] >= 0 for region in regions)
    assert all(region["max"][1] <= TransportRow.HEIGHT for region in regions)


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


def test_at_the_users_text_size_the_controls_have_the_designed_size() -> None:
    # Lux enlarges a drawing with the text, 1.46 times at the size of the design.
    commands = TransportRow(_playing(2, 3)).to_dict()["commands"]
    assert isinstance(commands, list)
    spans: list[tuple[float, float]] = []
    for shapes in (commands[:2], commands[2:3], commands[5:]):
        xs = [
            point[0] * 1.46
            for shape in shapes
            for name, point in shape.items()
            if name in {"min", "max", "p1", "p2", "p3"}
        ]
        spans.append((min(xs), max(xs)))
    previous, button, following = spans

    assert [high - low for low, high in spans] == pytest.approx([22, 52, 22], abs=1)
    assert button[0] - previous[1] == pytest.approx(38, abs=1)
    assert following[0] - button[1] == pytest.approx(38, abs=1)


def test_every_control_works_for_a_track_that_left_its_album() -> None:
    # Next then starts the album's first track, wherever the track once stood.
    view = PlayerView(PlayerMode.PLAYING, _SOURCE, None, unlisted=True)

    assert _controls(view) == ["prev", "pause", "next"]


def test_a_source_mpv_cannot_sound_has_the_controls_of_the_idle_window() -> None:
    # In the middle of an album, so that next would work if mpv did.
    stopped = replace(_playing(2, 3), mode=PlayerMode.STOPPED)

    assert TransportRow(stopped).to_dict() == TransportRow(PlayerView.idle()).to_dict()
