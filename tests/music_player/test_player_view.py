"""Tests for PlayerView, asserting the Z invariants I1/I2/I3 by name.

The model lives in ``docs/vox-music-player.tex``:

* I1 -- at most one album playing.
* I2 -- now-playing present iff playing.
* I3 -- a played album is catalogued (never names an unknown album).
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from punt_vox.core.types.programs.identifiers import ProgramName
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player.now_playing_block import NowPlayingBlock
from punt_vox.daemon.music_player.player_view import PlayerMode, PlayerView
from punt_vox.daemon.music_player.transport_row import TransportRow

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]
    type RadioFactory = Callable[[int, int], ProgramStatus]


def test_i1_at_most_one_album_playing(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    """I1: a playing view names exactly one album, never a set of several."""
    album = album_of("aa11bb", name="one")
    view = PlayerView.from_status(playing_of(album, 1, 3), (album,))
    assert view.mode is PlayerMode.PLAYING
    assert view.album == album.id  # a single id, not a collection


def test_i2_playing_iff_cursor_present(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    """I2: mode is playing exactly when an album and a now-playing cursor are set."""
    album = album_of("aa11bb")
    playing = PlayerView.from_status(playing_of(album, 2, 4), (album,))
    idle = PlayerView.from_status(ProgramStatus.idle(), (album,))

    assert (playing.mode is PlayerMode.PLAYING) is (playing.now_playing is not None)
    assert playing.now_playing == NowPlaying(index=2, of=4)
    assert idle.mode is PlayerMode.IDLE
    assert idle.now_playing is None
    assert idle.album is None


def test_i2_rejects_an_inconsistent_view(album_of: AlbumFactory) -> None:
    """I2: a view whose mode, album, and cursor disagree cannot be constructed."""
    album = album_of("aa11bb")
    with pytest.raises(ValueError, match="inconsistent PlayerView"):
        PlayerView(mode=PlayerMode.PLAYING, album=None, now_playing=None)
    with pytest.raises(ValueError, match="inconsistent PlayerView"):
        PlayerView(mode=PlayerMode.IDLE, album=album.id, now_playing=NowPlaying(1, 3))


def test_i3_only_names_a_catalogued_album(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    """I3: the playing album is drawn from the catalog; an unknown source is idle."""
    album = album_of("aa11bb", name="known")
    view = PlayerView.from_status(playing_of(album, 1, 3), (album,))
    assert view.album in {a.id for a in (album,)}


def test_i3_multi_album_radio_reads_idle(
    album_of: AlbumFactory, radio_of: RadioFactory
) -> None:
    """I3: a radio whose handle names no single catalogued album reads as idle."""
    album = album_of("aa11bb")
    view = PlayerView.from_status(radio_of(1, 5), (album,))
    assert view.mode is PlayerMode.IDLE
    assert view.album is None


def test_from_status_idle_when_nothing_plays(album_of: AlbumFactory) -> None:
    album = album_of("aa11bb")
    view = PlayerView.from_status(ProgramStatus.idle(), (album,))
    assert view == PlayerView.idle()


def test_t2_paused_keeps_the_cursor(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # T2 widened: a paused album is active, so the cursor is present (unlike idle).
    album = album_of("aa11bb", name="held")
    status = replace(playing_of(album, 2, 3), paused=True)
    view = PlayerView.from_status(status, (album,))
    assert view.mode is PlayerMode.PAUSED
    assert view.mode.is_active is True
    assert view.now_playing == NowPlaying(index=2, of=3)
    assert view.album == album.id


def test_status_paused_picks_the_paused_mode(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # The paused flag on the status is what distinguishes the two active modes.
    album = album_of("aa11bb")
    playing = PlayerView.from_status(playing_of(album, 1, 3), (album,))
    paused_status = replace(playing_of(album, 1, 3), paused=True)
    paused = PlayerView.from_status(paused_status, (album,))
    assert playing.mode is PlayerMode.PLAYING
    assert paused.mode is PlayerMode.PAUSED


def test_t2_rejects_a_paused_view_without_a_cursor(album_of: AlbumFactory) -> None:
    album = album_of("aa11bb")
    with pytest.raises(ValueError, match="inconsistent PlayerView"):
        PlayerView(mode=PlayerMode.PAUSED, album=album.id, now_playing=None)


def _off_the_album(album: Album, *, paused: bool) -> ProgramStatus:
    """Return the status of a loaded track that *album* no longer holds."""
    status = ProgramStatus.radio(ProgramName(album.locator), None)
    return replace(status, unlisted=True, paused=paused)


@pytest.mark.parametrize(
    ("paused", "mode"), [(False, PlayerMode.PLAYING), (True, PlayerMode.PAUSED)]
)
def test_a_track_off_its_album_keeps_the_album_active(
    album_of: AlbumFactory, *, paused: bool, mode: PlayerMode
) -> None:
    album = album_of("aa11bb")
    view = PlayerView.from_status(_off_the_album(album, paused=paused), (album,))
    assert (view.mode, view.album, view.now_playing) == (mode, album.id, None)


@pytest.mark.parametrize("paused", [False, True])
def test_every_control_works_for_a_track_off_its_album(
    album_of: AlbumFactory, *, paused: bool
) -> None:
    album = album_of("aa11bb")
    view = PlayerView.from_status(_off_the_album(album, paused=paused), (album,))
    children = TransportRow(view).to_dict()["children"]
    assert isinstance(children, list)
    assert [button["disabled"] for button in children] == [False] * 4


@pytest.mark.parametrize("paused", [False, True])
def test_the_heading_says_the_track_left_the_album(
    album_of: AlbumFactory, *, paused: bool
) -> None:
    album = album_of("aa11bb", name="Held")
    view = PlayerView.from_status(_off_the_album(album, paused=paused), (album,))
    heading, position = NowPlayingBlock(view, (album,)).elements()
    assert heading["content"] == "### Held"
    assert position["content"] == "a track no longer in the album"


def test_the_heading_does_not_contradict_the_status_line_in_a_call(
    album_of: AlbumFactory,
) -> None:
    album = album_of("aa11bb", name="Held")
    held = replace(_off_the_album(album, paused=True), call_held=True)
    # The window reads the listener's own pause, which a call does not set.
    view = PlayerView.from_status(replace(held, paused=False), (album,))
    _, position = NowPlayingBlock(view, (album,)).elements()
    assert held.summary().endswith(f" — paused on {position['content']}")


def test_t2_rejects_a_position_for_a_track_off_its_album(
    album_of: AlbumFactory,
) -> None:
    album = album_of("aa11bb")
    with pytest.raises(ValueError, match="inconsistent PlayerView"):
        PlayerView(PlayerMode.PLAYING, album.id, NowPlaying(1, 3), unlisted=True)


def test_t2_rejects_an_idle_view_with_a_track_off_its_album() -> None:
    with pytest.raises(ValueError, match="inconsistent PlayerView"):
        PlayerView(PlayerMode.IDLE, None, None, unlisted=True)
