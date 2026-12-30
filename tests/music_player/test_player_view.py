"""Tests for ``PlayerView``: what plays, as the window shows it."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from punt_vox.core.types.programs.playback_fault import (
    PlaybackFault,
    PlaybackFaultKind,
)
from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]
    type RadioFactory = Callable[[int, int], ProgramStatus]

_IDLE = PlayerView.idle()


def test_an_album_that_plays_is_named_as_the_table_names_it(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb", name="Hard-Won Calm")

    view = _IDLE.following(playing_of(album, 2, 4), (album,))

    assert view.mode is PlayerMode.PLAYING
    assert view.album == album.id
    assert view.source is not None
    assert view.source.name == "Hard-Won Calm"
    assert view.now_playing == NowPlaying(index=2, of=4)


def test_nothing_that_plays_is_the_idle_view(album_of: AlbumFactory) -> None:
    assert _IDLE.following(ProgramStatus.idle(), (album_of("aa11bb"),)) == _IDLE
    assert _IDLE.album is None


@pytest.mark.parametrize("has_next", [True, False])
def test_the_view_has_the_settings_and_whether_a_track_follows(
    album_of: AlbumFactory, playing_of: PlayingFactory, *, has_next: bool
) -> None:
    album = album_of("aa11bb")
    chosen = PlaybackSettings(shuffle=True, repeat=False, speed=1.25)
    status = replace(playing_of(album, 3, 3), settings=chosen, has_next=has_next)

    view = _IDLE.following(status, (album,))

    assert (view.settings, view.has_next) == (chosen, has_next)


def test_the_settings_stay_when_nothing_plays() -> None:
    chosen = PlaybackSettings(shuffle=True, repeat=True, speed=1.5)
    view = _IDLE.following(replace(ProgramStatus.idle(), settings=chosen), ())

    assert view == replace(_IDLE, settings=chosen)


def test_a_paused_album_is_held_with_its_position(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb")

    view = _IDLE.following(replace(playing_of(album, 2, 3), paused=True), (album,))

    assert view.mode is PlayerMode.PAUSED
    assert view.mode.is_active
    assert view.album == album.id
    assert view.now_playing == NowPlaying(index=2, of=3)


@pytest.mark.parametrize("paused", [False, True])
def test_finding_7_several_albums_are_active_and_named(
    album_of: AlbumFactory, radio_of: RadioFactory, *, paused: bool
) -> None:
    status = replace(radio_of(5, 36), paused=paused)

    view = _IDLE.following(status, (album_of("aa11bb"),))

    assert view.mode is (PlayerMode.PAUSED if paused else PlayerMode.PLAYING)
    assert view.source is not None
    assert view.source.name == "Several albums"
    assert view.album is None  # no one album, so no row is marked
    assert view.now_playing == NowPlaying(index=5, of=36)


@pytest.mark.parametrize("paused", [False, True])
def test_finding_6_a_deleted_album_stays_until_the_sound_stops(
    album_of: AlbumFactory, playing_of: PlayingFactory, *, paused: bool
) -> None:
    album = album_of("aa11bb", name="Night Drive")
    status = playing_of(album, 2, 3)
    playing = _IDLE.following(status, (album,))

    sounding = replace(status, now_playing=None, unlisted=True, paused=paused)
    view = playing.following(sounding, ())

    assert view.source == playing.source
    assert view.now_playing is None  # its old place is another track's, or no one's
    assert view.unlisted
    assert view.mode is (PlayerMode.PAUSED if paused else PlayerMode.PLAYING)
    assert view.following(ProgramStatus.idle(), ()) == _IDLE


def test_an_album_gone_from_the_catalog_keeps_its_name(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    """The daemon still counts its parts, but no album has its handle any more."""
    album = album_of("aa11bb", name="Night Drive")
    playing = _IDLE.following(playing_of(album, 2, 3), (album,))

    view = playing.following(playing_of(album, 3, 3), ())

    assert view.source == playing.source
    assert view.now_playing == NowPlaying(index=3, of=3)


def test_a_source_with_nothing_left_to_play_is_idle(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb")
    status = playing_of(album, 2, 3)
    ended = replace(
        status,
        now_playing=None,
        playback_error=PlaybackFault(0, "no parts", PlaybackFaultKind.NOTHING_TO_PLAY),
    )

    view = _IDLE.following(status, (album,)).following(ended, ())

    assert view == replace(_IDLE, trouble="stopped: no parts")


def test_another_source_without_a_position_does_not_inherit_the_old_name(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    first = album_of("aa11bb", name="First")
    second = album_of("cc22dd", name="Second")
    albums = (first, second)
    playing = _IDLE.following(playing_of(first, 2, 3), albums)

    starting = replace(playing_of(second, 1, 3), now_playing=None, unlisted=True)

    view = playing.following(starting, albums)
    assert view.source is not None
    assert view.source.name == "Second"
    assert view.now_playing is None


@pytest.mark.parametrize("paused", [False, True])
def test_a_track_that_left_its_album_plays_without_a_position(
    album_of: AlbumFactory, playing_of: PlayingFactory, *, paused: bool
) -> None:
    album = album_of("aa11bb", name="Night Drive")
    listed = playing_of(album, 2, 3)
    status = replace(listed, now_playing=None, unlisted=True, paused=paused)

    # The window knew its old place, which it must not go on showing.
    view = _IDLE.following(listed, (album,)).following(status, (album,))

    assert view.mode is (PlayerMode.PAUSED if paused else PlayerMode.PLAYING)
    assert view.album == album.id
    assert view.now_playing is None
    assert view.unlisted


def test_a_track_with_a_position_again_is_listed(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb", name="Night Drive")
    status = playing_of(album, 2, 3)
    left = replace(status, now_playing=None, unlisted=True)
    gone = _IDLE.following(left, (album,))

    assert not gone.following(status, (album,)).unlisted


@pytest.mark.parametrize("mode", [PlayerMode.PLAYING, PlayerMode.PAUSED])
def test_an_active_view_needs_a_source_and_a_position_or_none_to_have(
    mode: PlayerMode,
) -> None:
    source = PlayingSource("handle", "Name", None)
    with pytest.raises(ValueError, match="inconsistent PlayerView"):
        PlayerView(mode=mode, source=None, now_playing=NowPlaying(1, 3))
    with pytest.raises(ValueError, match="inconsistent PlayerView"):
        PlayerView(mode=mode, source=source, now_playing=None)
    with pytest.raises(ValueError, match="inconsistent PlayerView"):
        PlayerView(mode, source, NowPlaying(1, 3), unlisted=True)
    assert PlayerView(mode, source, None, unlisted=True).mode is mode


def test_an_idle_view_has_neither_source_nor_position() -> None:
    source = PlayingSource("handle", "Name", None)
    with pytest.raises(ValueError, match="inconsistent PlayerView"):
        PlayerView(mode=PlayerMode.IDLE, source=source, now_playing=NowPlaying(1, 3))
    with pytest.raises(ValueError, match="inconsistent PlayerView"):
        PlayerView(PlayerMode.IDLE, None, None, unlisted=True)


@pytest.mark.parametrize(
    ("paused", "mode"), [(False, PlayerMode.PLAYING), (True, PlayerMode.PAUSED)]
)
@pytest.mark.parametrize(
    "kind", [PlaybackFaultKind.PLAYER_UNAVAILABLE, PlaybackFaultKind.PLAYER_CRASH]
)
def test_while_mpv_may_come_back_the_controls_say_what_it_will_do(
    album_of: AlbumFactory,
    playing_of: PlayingFactory,
    kind: PlaybackFaultKind,
    mode: PlayerMode,
    *,
    paused: bool,
) -> None:
    album = album_of("aa11bb")
    fault = PlaybackFault(0, "no sound", kind)
    status = replace(playing_of(album, 2, 3), paused=paused, playback_error=fault)

    view = _IDLE.following(status, (album,))

    assert view.mode is mode
    assert view.trouble == "stopped: no sound"
    assert not view.can_skip


@pytest.mark.parametrize(
    "fault", [None, PlaybackFault(2, "bad file", PlaybackFaultKind.TRACK_ERROR)]
)
def test_a_skip_works_while_mpv_is_there(
    album_of: AlbumFactory, playing_of: PlayingFactory, fault: PlaybackFault | None
) -> None:
    album = album_of("aa11bb")
    down = replace(playing_of(album, 2, 3), playback_error=_CRASH)
    status = replace(down, playback_error=fault)

    assert _IDLE.following(down, (album,)).following(status, (album,)).can_skip


@pytest.mark.parametrize(
    ("kind", "paused", "can_skip"),
    [
        (PlaybackFaultKind.TRACK_ERROR, True, False),
        (PlaybackFaultKind.TRACK_ERROR, False, True),  # the next track comes by itself
        (PlaybackFaultKind.ALBUM_UNREADABLE, True, True),  # the track itself plays
    ],
)
def test_a_paused_track_that_cannot_be_played_has_nothing_to_skip_in(
    album_of: AlbumFactory,
    playing_of: PlayingFactory,
    kind: PlaybackFaultKind,
    *,
    paused: bool,
    can_skip: bool,
) -> None:
    album = album_of("aa11bb")
    status = replace(
        playing_of(album, 2, 3),
        paused=paused,
        playback_error=PlaybackFault(2, "bad file", kind),
    )

    assert _IDLE.following(status, (album,)).can_skip is can_skip


_CRASH = PlaybackFault(0, "mpv crashed; restarting", PlaybackFaultKind.PLAYER_CRASH)


@pytest.mark.parametrize("paused", [False, True])
def test_a_source_mpv_will_never_sound_is_stopped_where_it_was(
    album_of: AlbumFactory,
    playing_of: PlayingFactory,
    *,
    paused: bool,
) -> None:
    album = album_of("aa11bb")
    status = replace(
        playing_of(album, 2, 3),
        paused=paused,
        playback_error=PlaybackFault(0, "no sound", PlaybackFaultKind.PLAYER_FAILED),
    )

    view = _IDLE.following(status, (album,))

    assert view.mode is PlayerMode.STOPPED
    assert not view.mode.takes_controls
    assert view.album == album.id
    assert view.now_playing == NowPlaying(index=2, of=3)
    assert view.trouble == "stopped: no sound"


@pytest.mark.parametrize(
    "kind", [PlaybackFaultKind.TRACK_ERROR, PlaybackFaultKind.ALBUM_UNREADABLE]
)
def test_a_fault_playback_goes_on_after_leaves_the_controls_alone(
    album_of: AlbumFactory, playing_of: PlayingFactory, kind: PlaybackFaultKind
) -> None:
    album = album_of("aa11bb")
    status = replace(
        playing_of(album, 2, 3), playback_error=PlaybackFault(2, "bad file", kind)
    )

    view = _IDLE.following(status, (album,))

    assert view.mode is PlayerMode.PLAYING
    assert view.trouble == "bad file"


def test_a_dead_mpv_with_no_track_loaded_is_not_a_track_that_left(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb")
    before = _IDLE.following(playing_of(album, 2, 3), (album,))
    status = replace(playing_of(album, 2, 3), now_playing=None, playback_error=_CRASH)

    view = before.following(status, (album,))

    assert view == replace(_IDLE, trouble="stopped: mpv crashed; restarting")


def test_trouble_ends_with_the_fault(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb")
    status = playing_of(album, 2, 3)
    failed = _IDLE.following(replace(status, playback_error=_CRASH), (album,))

    assert failed.following(status, (album,)).trouble == ""
    assert failed.following(ProgramStatus.idle(), (album,)) == _IDLE
