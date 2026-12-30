"""``PlaybackChoices`` -- how the user wants each kind of program played, and kept."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.playback_settings import (
    PlaybackSettings,
    SettingChange,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from punt_vox.core.types.programs.playback_settings import SettingsRequest
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.settings_store import SettingsStore
    from punt_vox.daemon.programs.sleeper import Sleeper

__all__ = ["PlaybackChoices", "SettingsSaver"]

logger = logging.getLogger(__name__)

_FIRST_RETRY_SECONDS: Final = 1.0
_LONGEST_RETRY_SECONDS: Final = 60.0
# The player window shows it on one line, which holds about 60 characters.
_WARNING: Final = "Settings not saved; a restart may undo the change."


@final
class SettingsSaver:
    """Hold the settings that are not saved yet, and save them when it can."""

    __slots__ = (
        "_asked",
        "_failing",
        "_is_unread",
        "_on_recovery",
        "_sleeper",
        "_store",
        "_unsaved",
    )
    _store: SettingsStore
    _sleeper: Sleeper
    _unsaved: dict[Format, PlaybackSettings]  # empty once all is saved
    _failing: asyncio.Event
    _is_unread: bool  # the store may hold settings that nobody here knows of
    _asked: dict[Format, SettingsRequest]  # what was changed while it is unread
    _on_recovery: Callable[[], None]

    def __new__(
        cls, store: SettingsStore, sleeper: Sleeper, on_recovery: Callable[[], None]
    ) -> Self:
        """Create a saver that writes to *store* and waits between tries.

        Args:
            store: Where the settings are kept.
            sleeper: What waits between two tries.
            on_recovery: Called when a later try of :meth:`run` saves what could
                not be saved. A :meth:`save` that works is its caller's to announce.
        """
        self = super().__new__(cls)
        self._store = store
        self._sleeper = sleeper
        self._unsaved = {}
        self._failing = asyncio.Event()
        self._is_unread = False
        self._asked = {}
        self._on_recovery = on_recovery
        return self

    # None is the documented "everything is saved" answer.
    @property
    def warning(self) -> str | None:
        """Return the sentence saying a restart may undo a change."""
        return _WARNING if self._failing.is_set() else None

    def load(self) -> dict[Format, PlaybackSettings]:
        """Return the saved settings, or none if they cannot be read now.

        They are read again before anything is saved over them.
        """
        try:
            return self._store.load()
        except OSError as exc:
            logger.warning("cannot read the playback settings, using defaults: %r", exc)
            self._is_unread = True
            return {}

    def note(self, request: SettingsRequest) -> bool:
        """Keep *request* for the settings not read yet, and return whether it did.

        One that asks for what is already so counts too: the saved setting it
        replaces may be another.
        """
        if not self._is_unread or request.is_question:
            return False
        earlier = self._asked.get(request.kind, request)
        self._asked[request.kind] = earlier.followed_by(request)
        return True

    def save(self, settings: dict[Format, PlaybackSettings]) -> None:
        """Save *settings* now; when that fails, :meth:`run` tries again.

        Settings that could not be read before are read first, and *settings*
        becomes what they are with the noted requests applied.
        """
        self._unsaved = settings
        self._try_to_save()

    async def run(self) -> None:
        """Try again for as long as a save fails, and once more at the end."""
        wait = _FIRST_RETRY_SECONDS
        try:
            while True:
                await self._failing.wait()
                await self._sleeper.sleep(wait)
                if self._try_to_save():
                    self._on_recovery()
                wait = min(wait * 2, _LONGEST_RETRY_SECONDS)
                if not self._failing.is_set():
                    wait = _FIRST_RETRY_SECONDS
        finally:
            self._try_to_save()

    def _try_to_save(self) -> bool:
        """Write what is unsaved, and return whether that ended a failure."""
        if not self._unsaved:
            return False
        try:
            if self._is_unread:
                self._unsaved.update(self._store.load())
                for kind, asked in self._asked.items():
                    kept = self._unsaved.get(kind, PlaybackSettings())
                    self._unsaved[kind] = asked.applied_to(kept)
                self._asked = {}
                self._is_unread = False
            self._store.save(self._unsaved)
        except OSError as exc:
            if not self._failing.is_set():
                logger.warning("cannot save the playback settings, retrying: %r", exc)
            self._failing.set()
            return False
        self._unsaved = {}
        has_recovered = self._failing.is_set()
        if has_recovered:
            logger.info("saved the playback settings after an earlier failure")
        self._failing.clear()
        return has_recovered


@final
class PlaybackChoices:
    """Hold the settings of every kind of program, whatever plays."""

    __slots__ = ("_changes", "_saver", "_settings")
    _settings: dict[Format, PlaybackSettings]  # a kind left out has the defaults
    _changes: ChangeSignal | None  # None until the service attaches its signal
    _saver: SettingsSaver | None  # None while the choices are kept in memory only

    def __new__(cls) -> Self:
        """Create choices with every kind at the defaults."""
        self = super().__new__(cls)
        self._settings = {}
        self._changes = None
        self._saver = None
        return self

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the signal fired when a setting changes, or is saved late."""
        self._changes = changes

    def keep_in(
        self, store: SettingsStore, sleeper: Sleeper
    ) -> Callable[[], Coroutine[object, object, None]]:
        """Take up the settings in *store*, and save every change there.

        Returns:
            The job that saves again what could not be saved, for the daemon to run.
        """
        self._saver = SettingsSaver(store, sleeper, self._announce)
        self._settings.update(self._saver.load())
        return self._saver.run

    def of(self, kind: Format) -> PlaybackSettings:
        """Return the settings programs of *kind* play with."""
        return self._settings.get(kind, PlaybackSettings())

    def change(self, request: SettingsRequest) -> SettingChange:
        """Make the changes *request* names, and return every setting of its kind.

        Raises:
            ValueError: If the speed is not one a program can play at.
        """
        before = self.of(request.kind)
        after = request.applied_to(before)
        is_noted = self._saver is not None and self._saver.note(request)
        if after != before or is_noted:
            self._settings[request.kind] = after
            if self._saver is not None:
                self._saver.save(self._settings)
            self._announce()
        warning = None if self._saver is None else self._saver.warning
        return SettingChange(self.of(request.kind), warning)

    def _announce(self) -> None:
        """Tell the listeners that a setting or its warning is not what it was."""
        if self._changes is not None:
            self._changes.emit()
