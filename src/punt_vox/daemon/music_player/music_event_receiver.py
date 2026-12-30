"""Decode and apply music events without putting private values in diagnostics."""

from __future__ import annotations

import logging
from functools import partial
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.playback_settings import SettingChange
from punt_vox.daemon.music_player.lux_fault_boundary import LuxFaultBoundary
from punt_vox.daemon.music_player.player_event_codec import (
    AnchorUnresolvedError,
    PlayerEventCodec,
)
from punt_vox.daemon.music_player.player_events import Next
from punt_vox.daemon.music_player.wire import (
    CONTROL_KEY,
    MusicTopic,
    TransportControl,
)
from punt_vox.daemon.programs.nothing_to_play import AlbumNotPlayableError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from punt_vox.daemon.music_player.command_ports import ProgramSeam
    from punt_vox.daemon.music_player.player_events import PlayerEvent
    from punt_vox.daemon.music_player.presenter_ports import ScenePresenter

logger = logging.getLogger(__name__)


@final
class MusicEventReceiver:
    """Own the event boundary and its client-visible failure presentation."""

    __slots__ = ("_presenter", "_service")
    _presenter: ScenePresenter
    _service: ProgramSeam

    def __new__(cls, service: ProgramSeam, presenter: ScenePresenter) -> Self:
        """Bind playback and scene ports for inbound events."""
        self = super().__new__(cls)
        self._service = service
        self._presenter = presenter
        return self

    def receive(self, topic: str, payload: Mapping[str, object]) -> None:
        """Decode and apply once, surfacing unresolved anchors without logging them."""
        operation = self._operation(topic, payload)
        logger.info("[lux] received %s; applying", operation)
        with LuxFaultBoundary(logger, "dropping music event: reason=unexpected_error"):
            if topic == MusicTopic.TAB:
                self._select_tab(payload)
            else:
                self._decode_and_apply(topic, payload)
        if topic in {MusicTopic.PLAY, MusicTopic.TRACK}:
            self._release_row()

    def _select_tab(self, payload: Mapping[str, object]) -> None:
        """Pass on the tab the user is on; drop a report that names none."""
        try:
            tab = PlayerEventCodec.tab(payload)
        except ValueError:
            self._log_invalid_event()
            return
        self._presenter.select_tab(tab)

    def _decode_and_apply(self, topic: str, payload: Mapping[str, object]) -> None:
        """Apply one click; surface an unresolved anchor, drop a malformed frame."""
        codec = PlayerEventCodec(self._service.catalog_albums())
        try:
            event = codec.decode(topic, payload)
        except AnchorUnresolvedError as exc:
            logger.warning(
                "[lux] anchor on %s names no catalogued album; surfacing", topic
            )
            self._surface_resolve_failure(exc.anchor)
        except ValueError:
            self._log_invalid_event()
        else:
            self._apply(event)

    @staticmethod
    def _log_invalid_event() -> None:
        """Record a malformed frame or an unknown topic: a rejection, not a fault."""
        logger.warning("[lux] dropping music event: reason=invalid_event")

    def _release_row(self) -> None:
        """Make the clicked row clickable again, once the click has had its effect."""
        with LuxFaultBoundary(logger, "could not give the rows new keys"):
            self._presenter.release_row()

    @staticmethod
    def _operation(topic: str, payload: Mapping[str, object]) -> str:
        """Return what was clicked, for the log; never a value from outside."""
        control = payload.get(CONTROL_KEY)
        if topic == MusicTopic.CONTROL and control in {*TransportControl}:
            return f"{topic} {control}"
        return topic if topic in MusicTopic else "unknown"

    def _apply(self, event: PlayerEvent) -> None:
        """Apply an event, and show in the scene that it did not happen, if so."""
        outcome: object = None  # the daemon's answer to a click on an album
        with LuxFaultBoundary(
            logger, "music operation could not play; showing it in the scene"
        ) as fault:
            try:
                outcome = event.apply(self._service)
            except AlbumNotPlayableError as exc:
                logger.warning("[lux] could not play what was clicked: %s", exc)
                self._surface(
                    partial(
                        self._presenter.present_play_failure, exc.album, exc.reason
                    ),
                )
        if fault.failed():
            self._surface(partial(event.surface_failure, self._presenter))
        elif isinstance(outcome, SettingChange):
            self._confirm(outcome)
        elif outcome is False:
            reason = self._refusal(event)
            logger.info("[lux] ignoring transport control: %s", reason)
            self._surface(self._presenter.notify_changed)

    def _refusal(self, event: PlayerEvent) -> str:
        """Return why a click on a control did nothing."""
        if not self._service.status(user_pause_only=True).is_playing:
            return "Nothing playing."
        # Besides next, only a skip is refused while something plays.
        if isinstance(event, Next):
            return "No next track."
        return "The audio player is not ready."

    def _confirm(self, change: SettingChange) -> None:
        """Show that a changed setting could not be saved, if so."""
        if change.warning is not None:
            warn = self._presenter.present_unsaved_setting
            self._surface(partial(warn, change.warning))

    @staticmethod
    def _surface(present: Callable[[], None]) -> None:
        """Repaint after a click that did nothing, without leaking exception details."""
        with LuxFaultBoundary(logger, "could not surface the playback failure"):
            present()

    def _surface_resolve_failure(self, anchor: str) -> None:
        """Present a stale selection without leaking it through exception chains."""
        with LuxFaultBoundary(logger, "could not surface the resolve failure"):
            self._presenter.present_resolve_failure(anchor)
