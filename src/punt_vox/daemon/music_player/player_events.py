"""Inbound player events -- the receive leg's discriminated command union.

A click on an album row decodes into :class:`PlayAlbum` and a click on a transport
control into the event it names. Each knows how to :meth:`apply` itself to the
daemon, so the subscription dispatches by sending the event a message, never an
``if``-ladder on the topic (oo.md *Polymorphism Over Conditionals*, PY-OO-6).

The ``(topic, payload)`` boundary parser that builds these events lives in
:mod:`player_event_codec`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.command_ports import PlayerCommands
    from punt_vox.daemon.music_player.presenter_ports import FailurePresenter
    from punt_vox.daemon.programs.album_id import AlbumId

__all__ = [
    "Next",
    "Pause",
    "PlayAlbum",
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

        A play the user clicked can fail in :meth:`apply` -- the album vanished from
        the crate, or has no ready tracks -- without changing daemon state, so nothing
        else re-pushes the scene. The event names its own failure here rather than the
        subscription branching on the topic (PY-OO-6).
        """
        presenter.present_play_failure(self.album)


@final
@dataclass(frozen=True, slots=True)
class Prev:
    """A click on previous steps back one track."""

    def apply(self, service: PlayerCommands) -> bool:
        """Enqueue a step back one part (Z ``Prev``)."""
        return service.prev()

    def surface_failure(self, presenter: FailurePresenter) -> None:
        """Re-push the scene after a refused prev (names no album; double dispatch)."""
        presenter.present_transport_failure()


@final
@dataclass(frozen=True, slots=True)
class Next:
    """A click on next steps ahead one track."""

    def apply(self, service: PlayerCommands) -> bool:
        """Enqueue a step forward one part (Z ``Next``)."""
        return service.advance()

    def surface_failure(self, presenter: FailurePresenter) -> None:
        """Re-push the scene after a refused next (names no album; double dispatch)."""
        presenter.present_transport_failure()


@final
@dataclass(frozen=True, slots=True)
class Pause:
    """A click on pause suspends playback."""

    def apply(self, service: PlayerCommands) -> bool:
        """Suspend the active source in place (Z ``Pause``)."""
        return service.pause()

    def surface_failure(self, presenter: FailurePresenter) -> None:
        """Re-push the scene after a refused pause (names no album; double dispatch)."""
        presenter.present_transport_failure()


@final
@dataclass(frozen=True, slots=True)
class Resume:
    """A click on play resumes playback."""

    def apply(self, service: PlayerCommands) -> bool:
        """Continue the suspended source (Z ``Resume``)."""
        return service.resume()

    def surface_failure(self, presenter: FailurePresenter) -> None:
        """Re-push the scene after a refused resume (names no album; dispatch)."""
        presenter.present_transport_failure()


type PlayerEvent = PlayAlbum | Prev | Next | Pause | Resume
