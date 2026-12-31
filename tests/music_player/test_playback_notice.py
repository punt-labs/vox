"""Tests for PlaybackNotice: the transient status the scene projection carries.

The named constructors own every warning phrase, so these pin the exact user-facing
text and the catalogued-vs-vanished distinction the receive leg surfaces on a refused
play.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.music_player.album_names import AlbumNames
from punt_vox.daemon.music_player.one_line import STATUS_ROOM, OneLine
from punt_vox.daemon.music_player.playback_notice import PlaybackNotice
from punt_vox.daemon.music_player.wire import TransportControl
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.nothing_to_play import PlayRefusal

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


@pytest.mark.parametrize(
    ("reason", "text"),
    [
        (PlayRefusal.UNREADABLE, "⚠ couldn't play Techno Mix — it can't be read"),
        (PlayRefusal.EMPTY, "⚠ couldn't play Techno Mix — it has no finished tracks"),
        (
            PlayRefusal.BEING_MADE,
            "⚠ couldn't play Techno Mix — its first track is still being made",
        ),
        (PlayRefusal.MISSING, "⚠ couldn't play Techno Mix — its files were deleted"),
        (PlayRefusal.FAULT, "⚠ couldn't play Techno Mix"),
    ],
)
def test_play_failed_gives_the_true_reason(
    album_of: AlbumFactory, reason: PlayRefusal, text: str
) -> None:
    album = album_of("aa11bb", name="Techno Mix")
    notice = PlaybackNotice.play_failed(AlbumId("aa11bb"), reason, (album,))
    assert notice.message == text


@pytest.mark.parametrize(
    ("control", "text"),
    [
        (TransportControl.PREV, "⚠ couldn't go to the previous track"),
        (TransportControl.PAUSE, "⚠ couldn't pause"),
        (TransportControl.RESUME, "⚠ couldn't resume"),
        (TransportControl.NEXT, "⚠ couldn't go to the next track"),
        (TransportControl.BACK, "⚠ couldn't go back 10 seconds"),
        (TransportControl.FORWARD, "⚠ couldn't go forward 10 seconds"),
        (TransportControl.SHUFFLE_ON, "⚠ couldn't turn shuffle on"),
        (TransportControl.SHUFFLE_OFF, "⚠ couldn't turn shuffle off"),
        (TransportControl.REPEAT_ON, "⚠ couldn't turn repeat on"),
        (TransportControl.REPEAT_OFF, "⚠ couldn't turn repeat off"),
        (TransportControl.SLOWER, "⚠ couldn't change the speed"),
        (TransportControl.NORMAL_SPEED, "⚠ couldn't change the speed"),
        (TransportControl.FASTER, "⚠ couldn't change the speed"),
    ],
)
def test_control_failed_says_what_did_not_happen(
    control: TransportControl, text: str
) -> None:
    assert PlaybackNotice.control_failed(control).message == text


def test_play_failed_reports_a_vanished_album_by_id(album_of: AlbumFactory) -> None:
    # No lookup finds it -> "its files were deleted", falling back to the bare id.
    other = album_of("cc22dd", name="Ambient Drift")
    notice = PlaybackNotice.play_failed(
        AlbumId("aa11bb"), PlayRefusal.MISSING, (other,)
    )
    assert notice.message == "⚠ couldn't play aa11bb — its files were deleted"


@pytest.mark.parametrize("name", ["night-drive", "Techno Mix", None])
def test_a_refused_album_is_named_as_its_row_is(
    album_of: AlbumFactory, name: str | None
) -> None:
    # The user looks for the album in the table, so the warning has to use the name
    # the table shows, which for twins is not the name on file.
    albums = (album_of("aa11bb", name=name), album_of("cc22dd", name=name))
    row = AlbumNames(albums).friendly(albums[1])

    notice = PlaybackNotice.play_failed(AlbumId("cc22dd"), PlayRefusal.EMPTY, albums)

    assert notice.message == f"⚠ couldn't play {row} — it has no finished tracks"


def test_the_name_of_a_vanished_row_is_shown_without_the_rest_of_its_key() -> None:
    notice = PlaybackNotice.resolve_failed("Ghost\r##37")
    assert notice.message == "⚠ couldn't play Ghost — its files were deleted"


@pytest.mark.parametrize(
    "name",
    [
        "A Celebration Of Two Clean Rounds After The Critical Bug In The Mixer",
        "W" * 60,
        "i" * 150,
    ],
)
@pytest.mark.parametrize("reason", PlayRefusal)
def test_a_long_name_leaves_the_reason_whole_on_one_line(
    album_of: AlbumFactory, name: str, reason: PlayRefusal
) -> None:
    # A second line would push a scroll bar into the window and move the controls.
    def refused(name: str) -> str:
        album = album_of("aa11bb", name=name)
        return PlaybackNotice.play_failed(album.id, reason, (album,)).message

    message, short = refused(name), refused("X")

    assert OneLine(message).width <= STATUS_ROOM
    assert message.endswith(f"…{short.partition('X')[2]}")
    assert message.startswith(f"⚠ couldn't play {name[:5]}")


def test_the_long_name_of_a_vanished_row_leaves_the_reason_whole() -> None:
    message = PlaybackNotice.resolve_failed("Ghost Train " * 9).message

    assert OneLine(message).width <= STATUS_ROOM
    assert message.endswith("… — its files were deleted")
