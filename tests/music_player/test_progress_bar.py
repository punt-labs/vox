"""Tests for ``ProgressBar`` -- the bar and the two times under it."""

from __future__ import annotations

import pytest
from punt_lux.wire.model.elements.draw import DrawElement

from punt_vox.core.types.programs.playback_position import PlaybackPosition
from punt_vox.daemon.music_player.controls_place import ControlsPlace
from punt_vox.daemon.music_player.progress_bar import ProgressBar

from . import design

_PLACES = {
    "wide": (ControlsPlace.wide(design.ENLARGED), design.WIDE),
    "beside a cover": (
        ControlsPlace.beside_cover(design.ENLARGED),
        design.BESIDE_COVER,
    ),
}


@pytest.mark.parametrize("name", _PLACES)
def test_with_nothing_playing_the_bar_is_empty_between_two_dim_zeros(name: str) -> None:
    place, designed = _PLACES[name]
    bar, *times = design.commands(ProgressBar(place).to_dict())

    assert design.box([bar]) == pytest.approx(designed.bar, abs=0.5)
    assert bar["color"] == "#3A3A3A"
    assert [(t["text"], t["color"]) for t in times] == [("0:00", "#4A4A4A")] * 2
    (left, top), (right, _) = (design.corner(time) for time in times)
    # "0:00" is 37 pixels wide at the size of the design.
    assert (left, right + 37) == pytest.approx(designed.times, abs=0.5)
    assert top == pytest.approx(designed.times_top, abs=0.5)


def test_the_bar_cannot_be_clicked() -> None:
    drawing = ProgressBar(ControlsPlace.wide(design.ENLARGED)).to_dict()
    assert "regions" not in drawing
    assert "handlers" not in drawing


def _bar(elapsed_ms: int, duration_ms: int | None, now: float = 0) -> ProgressBar:
    position = PlaybackPosition(elapsed_ms, duration_ms, advancing=True, measured_at=0)
    return ProgressBar(ControlsPlace.wide(design.ENLARGED), position, now)


def _times(bar: ProgressBar) -> list[object]:
    return [c["text"] for c in design.commands(bar.to_dict()) if c["cmd"] == "text"]


def test_the_played_part_and_both_times_follow_the_track() -> None:
    track, played, *times = design.commands(_bar(72_000, 195_000).to_dict())

    assert design.box([track]) == pytest.approx(design.WIDE.bar, abs=0.5)
    left, top, right, bottom = design.box([played])
    assert (left, top, bottom) == pytest.approx((0, 16, 20), abs=0.5)
    assert right == pytest.approx(650 * 72 / 195, abs=0.5)
    assert played["color"] == "#FFFFFF"
    assert [(t["text"], t["color"]) for t in times] == [
        ("1:12", "#9A9A9A"),
        ("3:15", "#9A9A9A"),
    ]
    # "3:15" is 32.6 pixels wide at the size of the design.
    assert design.corner(times[1])[0] + 32.6 == pytest.approx(650, abs=0.5)


def test_the_bar_moves_on_with_the_clock_once_a_second() -> None:
    assert _times(_bar(1_000, 60_000, now=2.0)) == ["0:03", "1:00"]
    assert _bar(1_000, 60_000, 2.1).to_dict() == _bar(1_000, 60_000, 2.9).to_dict()


def test_the_bar_is_full_at_the_end_and_never_longer() -> None:
    _, played, *_ = design.commands(_bar(59_000, 60_000, now=99).to_dict())
    assert design.box([played])[2] == pytest.approx(650, abs=0.5)


@pytest.mark.parametrize("length", [None, 0])
def test_without_a_length_the_bar_stays_empty(length: int | None) -> None:
    bar = ProgressBar(
        ControlsPlace.wide(design.ENLARGED),
        PlaybackPosition(5_000, length, advancing=False, measured_at=0),
    )
    assert all(c["color"] != "#FFFFFF" for c in design.commands(bar.to_dict()))
    assert _times(bar) == (["0:05"] if length is None else ["0:00", "0:00"])


def test_hours_are_shown_when_there_are_any() -> None:
    assert _times(_bar(3_725_000, 7_200_000)) == ["1:02:05", "2:00:00"]


def test_lux_accepts_the_drawing() -> None:
    assert DrawElement.from_dict(_bar(1_000, 60_000).to_dict()).id == "music.progress"
