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

    __slots__ = ("_failing", "_is_unread", "_sleeper", "_store", "_unsaved")
    _store: SettingsStore
    _sleeper: Sleeper
    _unsaved: dict[Format, PlaybackSettings]  # empty once all is saved
    _failing: asyncio.Event
    _is_unread: bool  # the store may hold kinds that nobody here knows of

    def __new__(cls, store: SettingsStore, sleeper: Sleeper) -> Self:
        """Create a saver that writes to *store* and waits between tries."""
        self = super().__new__(cls)
        self._store = store
        self._sleeper = sleeper
        self._unsaved = {}
        self._failing = asyncio.Event()
        self._is_unread = False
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

    def save(self, settings: dict[Format, PlaybackSettings]) -> None:
        """Save *settings* now; when that fails, :meth:`run` tries again.

        A kind that is missing from *settings* and turns out to be in the store,
        which could not be read before, is added to them.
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
                self._try_to_save()
                wait = min(wait * 2, _LONGEST_RETRY_SECONDS)
                if not self._failing.is_set():
                    wait = _FIRST_RETRY_SECONDS
        finally:
            self._try_to_save()

    def _try_to_save(self) -> None:
        """Write what is unsaved; log when saving stops working and works again."""
        if not self._unsaved:
            return
        try:
            if self._is_unread:
                for kind, kept in self._store.load().items():
                    self._unsaved.setdefault(kind, kept)
                self._is_unread = False
            self._store.save(self._unsaved)
        except OSError as exc:
            if not self._failing.is_set():
                logger.warning("cannot save the playback settings, retrying: %r", exc)
            self._failing.set()
            return
        self._unsaved = {}
        if self._failing.is_set():
            logger.info("saved the playback settings after an earlier failure")
        self._failing.clear()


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
        """Wire the signal fired when a setting changes."""
        self._changes = changes

    def keep_in(
        self, store: SettingsStore, sleeper: Sleeper
    ) -> Callable[[], Coroutine[object, object, None]]:
        """Take up the settings in *store*, and save every change there.

        Returns:
            The job that saves again what could not be saved, for the daemon to run.
        """
        self._saver = SettingsSaver(store, sleeper)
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
        if after != before:
            self._settings[request.kind] = after
            if self._saver is not None:
                self._saver.save(self._settings)
            if self._changes is not None:
                self._changes.emit()
        warning = None if self._saver is None else self._saver.warning
        return SettingChange(after, warning)
