"""Tests for OneLine: untrusted text cut to the width of one painted line."""

from __future__ import annotations

import pytest

from punt_vox.daemon.music_player.one_line import OneLine


def test_line_breaks_become_spaces() -> None:
    assert OneLine("Night\r\nDrive\nMix").text == "Night Drive Mix"


def test_wide_letters_take_more_room_than_narrow_ones() -> None:
    assert OneLine("WWWW").width > 3 * OneLine("iiii").width


def test_a_letter_of_unknown_width_counts_as_a_wide_one() -> None:
    assert OneLine("漢字").width == OneLine("WW").width


def test_text_that_fits_is_whole() -> None:
    line = OneLine("Techno Mix")
    assert line.within(line.width) == "Techno Mix"


@pytest.mark.parametrize("raw", ["Two clean rounds", "WWWWWWWWWWWW", "i" * 60])
def test_a_cut_line_fits_and_ends_in_an_ellipsis(raw: str) -> None:
    cut = OneLine(raw).within(600)

    assert OneLine(cut).width <= 600
    assert cut.endswith("…")
    assert raw.startswith(cut[:-1])


def test_the_cut_never_leaves_a_space_before_the_ellipsis() -> None:
    line = OneLine("Night Drive Reprise")
    assert line.within(OneLine("Night Drive …").width) == "Night Drive…"


@pytest.mark.parametrize("room", [0, -100])
def test_with_no_room_only_the_ellipsis_is_left(room: int) -> None:
    assert OneLine("Night Drive").within(room) == "…"
