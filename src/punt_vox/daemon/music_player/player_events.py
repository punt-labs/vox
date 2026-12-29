"""Inbound player events -- the receive leg's discriminated command union.

A click on an album row decodes into :class:`PlayAlbum`, one on a track row into
:class:`PlayTrack`, and one on a transport
control into the event it names. Each knows how to :meth:`apply` itself to the
daemon, so the subscription dispatches by sending the event a message, never an
``if``-ladder on the topic (oo.md *Polymorphism Over Conditionals*, PY-OO-6).

The ``(topic, payload)`` boundary parser that builds these events lives in
:mod:`player_event_codec`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

from punt_vox.daemon.music_player.wire import TransportControl
from punt_vox.daemon.programs.nothing_to_play import PlayRefusal
from punt_vox.daemon.programs.selection import TrackFile

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.command_ports import PlayerCommands
    from punt_vox.daemon.music_player.presenter_ports import FailurePresenter
    from punt_vox.daemon.music_player.wire import TrackRow
    from punt_vox.daemon.programs.album_id import AlbumId

__all__ = [
    "Next",
    "Pause",
    "PlayAlbum",
    "PlayTrack",
    "PlayerEvent",
    "Prev",
    "Resume",
]


@final
@dataclass(frozen=True, slots=True)
class PlayAlbum:
    """Play one saved album -- ``music.play`` projected onto ``replay_album``."""

    album: AlbumId

    def apply(self, service: PlayerCommands) -> None:
        """Replay this album, displacing whatever was playing (Z model StartRadio)."""
        service.replay_album(self.album)

    def surface_failure(self, presenter: FailurePresenter) -> None:
        """Ask the scene to warn that this album could not play (double dispatch).

        Driven when :meth:`apply` failed for a reason that has nothing to do with the
        album. An album the daemon refuses names its reason itself, in the
        ``AlbumNotPlayableError`` it raises.
        """
        presenter.present_play_failure(self.album, PlayRefusal.FAULT)


@final
@dataclass(frozen=True, slots=True)
class PlayTrack:
    """Play one track of an album, and go on in order from there."""

    track: TrackRow

    def apply(self, service: PlayerCommands) -> None:
        """Start the track from its beginning, whatever plays or is paused."""
        service.replay_album(self.track.album, TrackFile(self.track.file))

    def surface_failure(self, presenter: FailurePresenter) -> None:
        """Ask the scene to warn that the track's album could not play.

        As for :class:`PlayAlbum`, a track the daemon refuses gives its own reason.
        """
        presenter.present_play_failure(self.track.album, PlayRefusal.FAULT)


@final
@dataclass(frozen=True, slots=True)
class Prev:
    """A click on previous steps back one track."""

    def apply(self, service: PlayerCommands) -> bool:
        """Enqueue a step back one part (Z ``Prev``)."""
        return service.prev()

    def surface_failure(self, presenter: FailurePresenter) -> None:
        """Ask the scene to warn that prev failed (double dispatch)."""
        presenter.present_transport_failure(TransportControl.PREV)


@final
@dataclass(frozen=True, slots=True)
class Next:
    """A click on next steps ahead one track."""

    def apply(self, service: PlayerCommands) -> bool:
        """Enqueue a step forward one part (Z ``Next``)."""
        return service.advance()

    def surface_failure(self, presenter: FailurePresenter) -> None:
        """Ask the scene to warn that next failed (double dispatch)."""
        presenter.present_transport_failure(TransportControl.NEXT)


@final
@dataclass(frozen=True, slots=True)
class Pause:
    """A click on pause suspends playback."""

    def apply(self, service: PlayerCommands) -> bool:
        """Suspend the active source in place (Z ``Pause``)."""
        return service.pause()

    def surface_failure(self, presenter: FailurePresenter) -> None:
        """Ask the scene to warn that pause failed (double dispatch)."""
        presenter.present_transport_failure(TransportControl.PAUSE)


@final
@dataclass(frozen=True, slots=True)
class Resume:
    """A click on play resumes playback."""

    def apply(self, service: PlayerCommands) -> bool:
        """Continue the suspended source (Z ``Resume``)."""
        return service.resume()

    def surface_failure(self, presenter: FailurePresenter) -> None:
        """Ask the scene to warn that resume failed (double dispatch)."""
        presenter.present_transport_failure(TransportControl.RESUME)


type PlayerEvent = PlayAlbum | PlayTrack | Prev | Next | Pause | Resume
