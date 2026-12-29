"""Session settings: the panel's held state, and how a control change lands in it."""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import TYPE_CHECKING, Self, final

from punt_vox.panel.control_push import ControlPush
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.state import PanelState

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.client.settings_exchange import SettingsExchange
    from punt_vox.core.types.session_settings import SettingsReply
    from punt_vox.panel.panel_scene import PanelScene
    from punt_vox.panel.selection_pick import PickOutcome

__all__ = ["PanelSettings"]


@final
class PanelSettings:
    """Hold a panel's settings and notice with one lock for atomic commits.

    The lock is never held while the daemon answers: the event loop takes it to
    draw the panel, so a slow daemon would hold up every click and the close.
    """

    _exchange: SettingsExchange
    _lock: threading.Lock
    _state: PanelState
    _notice: PanelNotice
    _refresh_notice: PanelNotice
    __slots__ = ("_exchange", "_lock", "_notice", "_refresh_notice", "_state")

    def __new__(cls, exchange: SettingsExchange) -> Self:
        """Create empty settings for a session; the daemon writes what changes."""
        self = super().__new__(cls)
        self._exchange = exchange
        self._lock = threading.Lock()
        self._state = PanelState.empty()
        self._notice = PanelNotice.silent()
        self._refresh_notice = PanelNotice.silent()
        return self

    def snapshot(self) -> PanelState:
        """Read the last confirmed settings."""
        with self._lock:
            return self._state

    def scene(self) -> PanelScene:
        """Read the confirmed settings and notice together."""
        with self._lock:
            notice = self._notice
            if not notice.is_present:
                notice = self._refresh_notice
            elif self._refresh_notice == PanelNotice.config_unreadable():
                notice = PanelNotice.warning(
                    f"{notice.message}\n{self._refresh_notice.message}"
                )
            return replace(self._state.scene(), notice=notice)

    def replace_if_current(
        self,
        before: PanelState,
        state: PanelState,
        control: PanelNotice | None,
        *,
        refresh_notice: PanelNotice | None = None,
    ) -> bool:
        """Install settings and notices together if *before* is still current.

        A foreground refresh retires the last control notice even on refusal.
        Polls pass ``control=None`` to preserve it. Keep readiness warnings separate so
        the next successful poll can clear them without another click.
        """
        with self._lock:
            if self._state is not before:
                return False
            previous = self._state, self._notice, self._refresh_notice
            if self._state != state:
                self._state = state
            if control is not None:
                self._notice = control
            self._refresh_notice = refresh_notice or PanelNotice.silent()
            return previous != (self._state, self._notice, self._refresh_notice)

    def note(self, notice: PanelNotice) -> None:
        """Set the notice without changing the confirmed settings."""
        with self._lock:
            self._notice = notice

    def preview(self, play: Callable[[str, PanelState], PanelNotice]) -> ControlPush:
        """Play the held voice back with *play*; answer the push the band needs.

        *play* runs outside the lock and returns the notice its outcome earns.
        A preview the caller just *heard* is the strongest evidence there is
        that voxd is reachable, so success clears any warning still standing
        -- otherwise a "voxd is unreachable" line outlives its own cause,
        contradicted by the audio that just played. Every other outcome says
        something, including the one where no voice is selected: a button
        press that changes nothing on screen reads as a broken panel.
        """
        shown = self.snapshot()
        notice = (
            PanelNotice.no_voice_selected()
            if shown.voice is None
            else play(shown.voice, shown)
        )
        with self._lock:
            if not notice.is_present:
                return self._cleared_notice()
            self._notice = notice
            return ControlPush.REFRESH

    def commit_speak(self, code: str) -> ControlPush:
        """Have the daemon persist the mic mode; update the held state with it."""
        # A refusal raises ConfigValueError, which the runner answers by reverting
        # the control and re-reading.
        reply = self._exchange.send("speak", code).checked()
        with self._lock:
            self._state = self._state.with_speak(code)
            self._notice = self._notice_for(reply)
            return ControlPush.REFRESH

    def commit_notify(self, code: str) -> ControlPush:
        """Have the daemon persist only the level, leaving Mic Mode to its control."""
        reply = self._exchange.send("notify", code).checked()
        with self._lock:
            self._state = self._state.with_notify(code)
            self._notice = self._notice_for(reply)
            return ControlPush.REFRESH

    @staticmethod
    def _notice_for(reply: SettingsReply) -> PanelNotice:
        """Say what the daemon told us -- a change held for retry is not yet saved."""
        if reply.warning is None:
            return PanelNotice.silent()
        return PanelNotice.warning(f"⚠ {reply.warning}")

    def install_pick(self, outcome: PickOutcome) -> ControlPush:
        """Show the daemon's reply; answer the push the control needs.

        The daemon serializes selection changes, so the reply is the confirmed
        voice choice and replaces the held one. Notify and speak are not the
        daemon's: a click on either while the pick was in flight is newer than the
        state the pick began with, so the held values are kept. A control the
        user already moved on screen is put back (:attr:`~ControlPush.CORRECT`)
        unless the pick was taken as asked; a taken pick that changes nothing
        asks for no push.
        """
        with self._lock:
            state = replace(
                outcome.state, notify=self._state.notify, speak=self._state.speak
            )
            changed = (state, outcome.notice) != (self._state, self._notice)
            self._state = state
            self._notice = outcome.notice
        if outcome.corrects:
            return ControlPush.CORRECT
        return ControlPush.REFRESH if changed else ControlPush.NONE

    def _cleared_notice(self) -> ControlPush:
        """Drop any displayed notice; answer the push that drop needs.

        Callers hold ``_lock``, which is not reentrant, so this never takes
        it. That is a contract the type system cannot state: reading
        ``is_present`` and writing ``_notice`` is a read-modify-write, and a
        caller that arrives without the lock does not deadlock loudly -- it
        races another thread's notice and loses one silently.

        Only an already-silent panel is a true no-op: clearing a visible
        notice changes the scene and needs a refresh.
        """
        if not self._notice.is_present:
            return ControlPush.NONE
        self._notice = PanelNotice.silent()
        return ControlPush.REFRESH
