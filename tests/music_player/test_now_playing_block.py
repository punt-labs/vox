"""Tests for the window's title: an untrusted line painted as one inert heading."""

from __future__ import annotations

from punt_vox.daemon.music_player.now_playing_block import HeadingText
from punt_vox.daemon.music_player.one_line import OneLine

_ROOMY = 9999


def test_markdown_in_a_name_is_painted_as_written() -> None:
    heading = HeadingText(OneLine("*x* #h [a](b)"), _ROOMY)
    assert heading.escaped == "\\*x\\* \\#h \\[a\\]\\(b\\)"


def test_a_line_break_cannot_open_a_second_heading() -> None:
    element = HeadingText(OneLine("Evil\n# Pwned\r\nend"), _ROOMY).element("t")

    assert element["content"] == "### Evil \\# Pwned end"
    assert element["tooltip"] == "Evil # Pwned end"


def test_a_long_name_stays_on_one_line_with_the_whole_of_it_in_the_tooltip() -> None:
    # A wrapped title would push every control below it down.
    name = "Two clean rounds after the critical bug"
    room = OneLine("Two clean rounds af…").width
    element = HeadingText(OneLine(name), room).element("t")

    assert element["content"] == "### Two clean rounds af…"
    assert element["tooltip"] == name
