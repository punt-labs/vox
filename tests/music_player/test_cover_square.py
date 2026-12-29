"""Tests for ``CoverSquare`` -- a cover, or a drawn note of the same size."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from punt_lux.wire.model.elements.draw import DrawElement
from punt_lux.wire.model.elements.image import ImageElement

from punt_vox.daemon.music_player.player_header import CoverSquare
from punt_vox.daemon.music_player.window_look import PALETTES, WindowLook
from punt_vox.daemon.music_player.window_size import WindowSize

from . import design

_COVER = Path("/covers/night-drive.png")


def _side(square: dict[str, object]) -> int:
    assert square["width"] == square["height"]
    return cast("int", square["width"])


@pytest.mark.parametrize("width", [0, 346, 400, 507, 688, 1000])
@pytest.mark.parametrize("text_scale", [1.0, 12.5 / 10.5, design.ENLARGED, 2.0])
def test_the_note_is_as_large_as_a_cover(text_scale: float, width: int) -> None:
    size = WindowSize(text_scale, width)
    cover, note = (
        _side(CoverSquare(path, WindowLook(size)).to_dict()) for path in (_COVER, None)
    )

    # An image is measured in pixels and a drawing in units of lux.
    assert note * text_scale == pytest.approx(cover, abs=0.51)
    room = min(300, size.column)
    assert room - text_scale - 0.51 < cover < room + 0.51


def test_at_the_default_width_and_usual_text_size_the_side_is_300() -> None:
    look = WindowLook(WindowSize(12.5 / 10.5))
    assert _side(CoverSquare(_COVER, look).to_dict()) == 300
    assert _side(CoverSquare(None, look).to_dict()) * 12.5 / 10.5 == pytest.approx(300)


@pytest.mark.parametrize("width", [0, 688])
@pytest.mark.parametrize("text_scale", [1.0, 12.5 / 10.5, 2.0])
def test_the_note_is_in_the_middle_and_shrinks_with_the_square(
    text_scale: float, width: int
) -> None:
    square = CoverSquare(None, WindowLook(WindowSize(text_scale, width))).to_dict()
    side = _side(square) * text_scale
    border, inner, *note = design.commands(square)

    assert design.box([border], enlarged=text_scale) == pytest.approx(
        (0, 0, side, side), abs=0.01
    )
    assert design.box([inner], enlarged=text_scale) == pytest.approx(
        (1, 1, side - 1, side - 1), abs=0.01
    )
    left, top, right, bottom = design.box(note, enlarged=text_scale)
    assert (left + right, top + bottom) == pytest.approx((side, side), abs=0.01)
    assert (right - left, bottom - top) == pytest.approx(
        (side * 79.2 / 200, side * 83.6 / 200), abs=0.01
    )


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_note_has_the_colours_of_the_theme(theme: str) -> None:
    palette = PALETTES["light" if theme == "light" else "dark"]
    border, inner, *note = design.commands(
        CoverSquare(None, WindowLook(palette=palette)).to_dict()
    )

    assert (border["color"], inner["color"]) == (
        palette.cover_border,
        palette.cover_square,
    )
    assert {shape["color"] for shape in note} == {palette.cover_note}


def test_lux_accepts_both() -> None:
    cover, note = (CoverSquare(p, design.LOOK).to_dict() for p in (_COVER, None))
    assert ImageElement.from_dict(cover).validate() == ()
    assert DrawElement.from_dict(note).id == "music.note"
