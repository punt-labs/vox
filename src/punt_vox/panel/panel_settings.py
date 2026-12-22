"""Session settings: the panel's held state, and how a control change lands in it."""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import TYPE_CHECKING, Self, final

from punt_vox.panel.control_push import ControlPush
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.state import PanelState

if TYPE_CHECKING:
    from punt_vox.panel.panel_scene import PanelScene
    from punt_vox.panel.ports import SettingsStore
    from punt_vox.panel.selection_pick import PickOutcome

__all__ = ["PanelSettings"]


@final
class PanelSettings:
    """Hold a panel's settings and notice with one lock for atomic commits."""

    _store: SettingsStore
    _lock: threading.Lock
    _state: PanelState
    _notice: PanelNotice
    _refresh_notice: PanelNotice
    __slots__ = ("_lock", "_notice", "_refresh_notice", "_state", "_store")

    def __new__(cls, store: SettingsStore) -> Self:
        """Create empty settings for a session."""
        self = super().__new__(cls)
        self._store = store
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
        notice: PanelNotice,
        *,
        refresh_notice: bool = False,
    ) -> bool:
        """Install changed settings or notice if *before* is still current."""
        with self._lock:
            if self._state is not before:
                return False
            changed = self._state != state
            if changed:
                self._state = state
            if refresh_notice:
                changed = self._refresh_notice != notice or changed
                self._refresh_notice = notice
                return changed
            changed = (
                self._notice != notice or self._refresh_notice.is_present or changed
            )
            self._notice = notice
            self._refresh_notice = PanelNotice.silent()
            return changed

    def note(self, notice: PanelNotice) -> None:
        """Set the notice without changing the confirmed settings."""
        with self._lock:
            self._notice = notice

    def note_preview(self, notice: PanelNotice) -> ControlPush:
        """Apply a preview outcome and report whether the notice band changed."""
        with self._lock:
            if not notice.is_present:
                return self._cleared_notice()
            self._notice = notice
            return ControlPush.REFRESH

    def commit_speak(self, code: str) -> ControlPush:
        """Persist the mic mode and update the held state as one atomic step."""
        with self._lock:
            self._store.write_fields({"speak": code})
            self._state = self._state.with_speak(code)
            self._notice = PanelNotice.silent()
            return ControlPush.REFRESH

    def commit_notify(self, code: str) -> ControlPush:
        """Persist the notification level, enabling speech for Continuous."""
        with self._lock:
            state = self._state.with_notify(code)
            updates = {"notify": code}
            if code == "c":
                updates["speak"] = "y"
                state = state.with_speak("y")
            self._store.write_fields(updates)
            self._state = state
            self._notice = PanelNotice.silent()
            return ControlPush.REFRESH

    def install_pick(self, outcome: PickOutcome) -> ControlPush:
        """Show the daemon's reply; answer the push the control needs.

        The daemon serializes selection changes, so the reply is the confirmed
        state and replaces the held one. A control the user already moved on
        screen is put back (:attr:`~ControlPush.CORRECT`) unless the pick was
        taken as asked; a taken pick that changes nothing asks for no push.
        """
        with self._lock:
            changed = (outcome.state, outcome.notice) != (self._state, self._notice)
            self._state = outcome.state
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
