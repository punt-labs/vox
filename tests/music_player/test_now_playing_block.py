"""Tests for the window's title: an untrusted line painted as one inert heading."""

from __future__ import annotations

import pytest

from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player.now_playing_block import HeadingText, NowPlayingBlock
from punt_vox.daemon.music_player.one_line import OneLine
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)
from punt_vox.daemon.music_player.window_size import WindowSize
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.track_details import TrackDetails

from . import design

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


def _lines(
    album: str, track: TrackDetails | None, size: WindowSize = design.SIZE
) -> tuple[str, dict[str, object]]:
    """Return the title and the line under it for track 2 of 12 of ``album``."""
    source = PlayingSource("handle", album, AlbumId("aa11bb"))
    view = PlayerView(PlayerMode.PLAYING, source, NowPlaying(index=2, of=12))
    title, detail = NowPlayingBlock(view, (), track, size).elements()
    return str(title["content"]), detail


def test_the_title_is_the_track_and_the_line_under_it_names_the_album() -> None:
    title, detail = _lines("Night Drive", TrackDetails("Dreamwave"))
    assert title == "### Dreamwave"
    assert detail["content"] == "Night Drive  \N{MIDDLE DOT}  2 of 12"
    assert detail["tooltip"] == ""


def test_until_the_track_is_known_the_title_is_the_album() -> None:
    title, detail = _lines("Night Drive", None)
    assert (title, detail["content"]) == ("### Night Drive", "2 of 12")


_LONG = "A celebration of two clean rounds after the critical bug was found " * 2


def test_a_long_album_name_is_cut_and_the_place_in_it_stays() -> None:
    _, detail = _lines(_LONG, TrackDetails("Dreamwave"))

    shown = str(detail["content"])
    assert shown.endswith("…  \N{MIDDLE DOT}  2 of 12")
    assert 1500 < OneLine(shown).width <= 1700
    assert detail["tooltip"] == f"{_LONG}  \N{MIDDLE DOT}  2 of 12"


# What one line held on the screen in a column of 316 pixels at the design's text size.
_TITLE_LINE, _DETAIL_LINE = 1390, 1700


@pytest.mark.parametrize("width", [0, 250, 346, 507, 688, 1000])
@pytest.mark.parametrize("text_scale", [1.0, 12.5 / 10.5, design.ENLARGED, 2.0])
def test_both_lines_fit_the_column_at_every_width_and_text_size(
    text_scale: float, width: int
) -> None:
    size = WindowSize(text_scale, width)
    held = (size.column / text_scale) / (316 / design.ENLARGED)

    title, detail = _lines(_LONG, TrackDetails(_LONG), size)

    heading, shown = title.removeprefix("### "), str(detail["content"])
    assert heading.endswith("…")
    assert OneLine(heading).width <= _TITLE_LINE * held
    assert shown.endswith("2 of 12")
    assert OneLine(shown).width <= _DETAIL_LINE * held


def test_where_no_letter_of_the_album_fits_only_the_place_in_it_is_left() -> None:
    size = WindowSize(2.0, width=0)
    _, detail = _lines("Night Drive", TrackDetails("Dreamwave"), size)
    assert detail["content"] == "2 of 12"
    assert detail["tooltip"] == "Night Drive  \N{MIDDLE DOT}  2 of 12"


@pytest.mark.parametrize("unlisted", [False, True])
def test_the_words_vox_writes_itself_fit_whole_at_the_default_width(
    unlisted: bool,
) -> None:
    source = PlayingSource("handle", "Night Drive", AlbumId("aa11bb"))
    left = PlayerView(PlayerMode.PLAYING, source, None, unlisted=True)
    view = left if unlisted else PlayerView.idle()
    for line in NowPlayingBlock(view, (), None, design.SIZE).elements():
        assert "…" not in str(line["content"])


@pytest.mark.parametrize("text_size", [10.5, 12.5])
def test_an_empty_catalog_says_how_to_get_an_album_in_whole_lines(
    text_size: float,
) -> None:
    size = WindowSize(text_size / 10.5, 688)
    title, detail = NowPlayingBlock(PlayerView.idle(), (), None, size).elements()
    assert (title["content"], detail["content"]) == (
        "### No albums yet",
        "Ask Vox to create one.",
    )


def test_a_line_break_in_an_album_name_opens_no_second_line() -> None:
    _, detail = _lines("Night\nDrive", TrackDetails("Dreamwave"))
    assert detail["content"] == "Night Drive  \N{MIDDLE DOT}  2 of 12"
