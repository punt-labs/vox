"""Tests for PlaybackNotice: the transient status the scene projection carries.

The named constructors own every warning phrase, so these pin the exact user-facing
text and the catalogued-vs-vanished distinction the receive leg surfaces on a refused
play.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.music_player.album_names import AlbumNames
from punt_vox.daemon.music_player.playback_notice import PlaybackNotice
from punt_vox.daemon.programs.album_id import AlbumId

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]


def test_silent_notice_is_empty_and_absent() -> None:
    notice = PlaybackNotice.silent()
    assert notice.message == ""
    assert notice.is_present is False


def test_warning_notice_carries_its_message() -> None:
    notice = PlaybackNotice.warning("⚠ boom")
    assert notice.message == "⚠ boom"
    assert notice.is_present is True


def test_play_failed_names_a_catalogued_empty_album(album_of: AlbumFactory) -> None:
    # Still in the crate but unplayable -> "no tracks yet", named by its curated name.
    album = album_of("aa11bb", name="Techno Mix")
    notice = PlaybackNotice.play_failed(AlbumId("aa11bb"), (album,))
    assert notice.message == "⚠ couldn't play Techno Mix — it has no tracks yet"


def test_play_failed_reports_a_vanished_album_by_id(album_of: AlbumFactory) -> None:
    # No lookup finds it -> "no longer in the crate", falling back to the bare id.
    other = album_of("cc22dd", name="Ambient Drift")
    notice = PlaybackNotice.play_failed(AlbumId("aa11bb"), (other,))
    assert notice.message == "⚠ couldn't play aa11bb — no longer in the crate"


@pytest.mark.parametrize("name", ["night-drive", "Techno Mix", None])
def test_a_refused_album_is_named_as_its_row_is(
    album_of: AlbumFactory, name: str | None
) -> None:
    # The user looks for the album in the table, so the warning has to use the name
    # the table shows, which for twins is not the name on file.
    albums = (album_of("aa11bb", name=name), album_of("cc22dd", name=name))
    row = AlbumNames(albums).friendly(albums[1])

    notice = PlaybackNotice.play_failed(AlbumId("cc22dd"), albums)

    assert notice.message == f"⚠ couldn't play {row} — it has no tracks yet"


def test_the_name_of_a_vanished_row_is_shown_without_the_blanks_of_its_key() -> None:
    notice = PlaybackNotice.resolve_failed("Ghost \N{NO-BREAK SPACE} ")
    assert notice.message == "⚠ couldn't play Ghost — no longer in the crate"
