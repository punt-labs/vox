"""Tests for the window's title: an untrusted line painted as one inert heading."""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player.now_playing_block import HeadingText, NowPlayingBlock
from punt_vox.daemon.music_player.one_line import OneLine
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.track_details import TrackDetails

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
    album: str, track: TrackDetails | None, cover: Path | None = None
) -> tuple[object, dict[str, object]]:
    """Return the title and the line under it for track 2 of 12 of ``album``."""
    source = PlayingSource("handle", album, AlbumId("aa11bb"), cover)
    view = PlayerView(PlayerMode.PLAYING, source, NowPlaying(index=2, of=12))
    title, detail = NowPlayingBlock(view, (), track).elements()
    return title["content"], detail


def test_the_title_is_the_track_and_the_line_under_it_names_the_album() -> None:
    title, detail = _lines("Night Drive", TrackDetails("Dreamwave"))
    assert title == "### Dreamwave"
    assert detail["content"] == "Night Drive  \N{MIDDLE DOT}  2 of 12"
    assert detail["tooltip"] == ""


def test_until_the_track_is_known_the_title_is_the_album() -> None:
    title, detail = _lines("Night Drive", None)
    assert (title, detail["content"]) == ("### Night Drive", "2 of 12")


@pytest.mark.parametrize("cover", [None, Path("/covers/a.png")])
def test_a_long_album_name_is_cut_and_the_place_in_it_stays(cover: Path | None) -> None:
    name = "A celebration of two clean rounds after the critical bug was found " * 2
    _, detail = _lines(name, TrackDetails("Dreamwave"), cover)

    shown = str(detail["content"])
    assert shown.endswith("…  \N{MIDDLE DOT}  2 of 12")
    assert OneLine(shown).width <= (3600 if cover is None else 1700)
    assert detail["tooltip"] == f"{name}  \N{MIDDLE DOT}  2 of 12"


def test_a_line_break_in_an_album_name_opens_no_second_line() -> None:
    _, detail = _lines("Night\nDrive", TrackDetails("Dreamwave"))
    assert detail["content"] == "Night Drive  \N{MIDDLE DOT}  2 of 12"
