"""Tests for ``DesignCanvas`` -- pixels of the design become the units lux enlarges."""

from __future__ import annotations

import pytest

from punt_vox.daemon.music_player.design_canvas import DesignCanvas

from . import design

_COLOR = "#FFFFFF"
_LOWER = DesignCanvas(2.0, top=10)


def test_a_place_is_divided_by_the_text_size_and_counted_from_the_canvas() -> None:
    assert _LOWER.point((100, 50)) == [50, 15]


def test_a_rectangle_is_filled_between_its_corners() -> None:
    assert _LOWER.rect((0, 20), (100, 50), _COLOR) == {
        "cmd": "rect",
        "min": [0, 0],
        "max": [50, 15],
        "color": _COLOR,
        "filled": True,
    }


def test_a_triangle_points_from_its_upright_side_to_its_tip() -> None:
    assert _LOWER.triangle(base=40, tip=20, middle=60, half=10, color=_COLOR) == {
        "cmd": "triangle",
        "p1": [20, 15],
        "p2": [20, 25],
        "p3": [10, 20],
        "color": _COLOR,
        "filled": True,
    }


def test_a_line_goes_through_its_points_as_thick_as_in_the_design() -> None:
    assert _LOWER.line([(0, 20), (40, 60)], 2, _COLOR) == {
        "cmd": "polyline",
        "points": [[0, 0], [20, 20]],
        "color": _COLOR,
        "thickness": 1,
    }


# How wide lux draws them at the text size of the design, in pixels.
@pytest.mark.parametrize(
    ("digits", "width"),
    [("0:00", 37), ("1.0x", 31.7), ("1.25x", 41.7), ("-10s", 34.3), ("+10s", 37.8)],
)
def test_a_text_has_its_middle_where_it_is_asked_for(digits: str, width: float) -> None:
    canvas = DesignCanvas(design.ENLARGED)
    text = canvas.text_around((100, 50), digits, _COLOR)
    left, top = design.corner(text)

    assert canvas.width_of(digits) == pytest.approx(width, abs=0.1)
    assert left + width / 2 == pytest.approx(100, abs=0.1)
    assert top == pytest.approx(50 - 7.5 * design.ENLARGED, abs=0.1)
