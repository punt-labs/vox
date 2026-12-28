"""Tests for the window's title: an untrusted line painted as one inert heading."""

from __future__ import annotations

from punt_vox.daemon.music_player.now_playing_block import HeadingText


def test_markdown_in_a_name_is_painted_as_written() -> None:
    assert HeadingText("*x* #h [a](b)", 40).escaped == "\\*x\\* \\#h \\[a\\]\\(b\\)"


def test_a_line_break_cannot_open_a_second_heading() -> None:
    element = HeadingText("Evil\n# Pwned\r\nend", 40).element("t")

    assert element["content"] == "### Evil \\# Pwned end"
    assert element["tooltip"] == "Evil # Pwned end"


def test_a_name_that_fits_is_not_shortened() -> None:
    assert HeadingText("Techno Mix", 10).escaped == "Techno Mix"


def test_a_long_name_stays_on_one_line_with_the_whole_of_it_in_the_tooltip() -> None:
    # A wrapped title would push every control below it down.
    name = "Two clean rounds after the critical bug"
    element = HeadingText(name, 20).element("t")

    assert element["content"] == "### Two clean rounds af…"
    assert element["tooltip"] == name


def test_the_cut_never_leaves_a_space_before_the_ellipsis() -> None:
    assert HeadingText("Night Drive Reprise", 13).escaped == "Night Drive…"
