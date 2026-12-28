"""Tests for ``ProgressBar`` -- the bar and the two times under it."""

from __future__ import annotations

import pytest

from punt_vox.daemon.music_player.controls_place import ControlsPlace
from punt_vox.daemon.music_player.progress_bar import ProgressBar

from . import design

_PLACES = {
    "wide": (ControlsPlace.wide(), design.WIDE),
    "beside a cover": (ControlsPlace.beside_cover(), design.BESIDE_COVER),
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
    drawing = ProgressBar(ControlsPlace.wide()).to_dict()
    assert "regions" not in drawing
    assert "handlers" not in drawing
