"""Tests for the player events: the polymorphic apply and failure double-dispatch.

Each event maps to exactly one daemon command -- the Z model's total ``dispatch``
(invariant V) -- and names its own failure surface (double dispatch), so the
subscription never branches on the topic. Decoding lives with
:class:`PlayerEventCodec` in ``test_player_event_codec``.
"""

from __future__ import annotations

from typing import final

from _playback_doubles import UnusedPlaybackControls

from punt_vox.daemon.music_player.player_events import (
    Next,
    Pause,
    PlayAlbum,
    Prev,
    Resume,
)
from punt_vox.daemon.music_player.wire import TransportControl
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.nothing_to_play import PlayRefusal


@final
class _FakeCommands(UnusedPlaybackControls):
    """A PlayerCommands double recording each command the events apply."""

    def __init__(self) -> None:
        self.played: list[AlbumId] = []
        self.nexts = 0
        self.prevs = 0
        self.pauses = 0
        self.resumes = 0

    def replay_album(self, album_id: AlbumId, track: object = None) -> None:
        self.played.append(album_id)

    def advance(self) -> bool:
        self.nexts += 1
        return True

    def prev(self) -> bool:
        self.prevs += 1
        return True

    def pause(self) -> bool:
        self.pauses += 1
        return True

    def resume(self) -> bool:
        self.resumes += 1
        return True


def test_play_album_applies_exactly_one_replay() -> None:
    service = _FakeCommands()
    PlayAlbum(AlbumId("aa11bb")).apply(service)
    assert service.played == [AlbumId("aa11bb")]


def test_transport_events_each_apply_to_one_daemon_call() -> None:
    # Invariant V: each transport event maps to exactly one daemon transition.
    service = _FakeCommands()
    Prev().apply(service)
    Next().apply(service)
    Pause().apply(service)
    Resume().apply(service)
    assert (service.prevs, service.nexts, service.pauses, service.resumes) == (
        1,
        1,
        1,
        1,
    )
    assert service.played == []  # transport never replays


@final
class _FakePresenter:
    """A FailurePresenter double recording which failure each event surfaces."""

    def __init__(self) -> None:
        self.play_failures: list[tuple[AlbumId, PlayRefusal]] = []
        self.transport_failures: list[TransportControl] = []
        self.resolve_failures: list[str] = []

    def present_play_failure(self, album: AlbumId, reason: PlayRefusal) -> None:
        self.play_failures.append((album, reason))

    def present_transport_failure(self, control: TransportControl) -> None:
        self.transport_failures.append(control)

    def present_resolve_failure(self, anchor: str) -> None:
        self.resolve_failures.append(anchor)

    def present_unsaved_setting(self, warning: str) -> None:  # pragma: no cover
        raise NotImplementedError


def test_play_album_surfaces_its_own_play_failure() -> None:
    # Double dispatch: the event names its failure, no topic branch in the caller.
    presenter = _FakePresenter()
    PlayAlbum(AlbumId("aa11bb")).surface_failure(presenter)
    assert presenter.play_failures == [(AlbumId("aa11bb"), PlayRefusal.FAULT)]


def test_transport_events_surface_a_transport_failure() -> None:
    presenter = _FakePresenter()
    for event in (Prev(), Pause(), Resume(), Next()):
        event.surface_failure(presenter)
    assert presenter.transport_failures == ["prev", "pause", "resume", "next"]
    assert presenter.play_failures == []
