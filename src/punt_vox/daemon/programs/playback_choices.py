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
_UNSAVED: Final = "Settings not saved; a restart may undo the change."
_UNREAD: Final = "Saved settings could not be read; trying again."


@final
class SettingsSaver:
    """Read the settings and save the changes, again and again until each works."""

    __slots__ = (
        "_asked",
        "_is_unread",
        "_is_unsaved",
        "_on_news",
        "_pending",
        "_settings",
        "_sleeper",
        "_store",
    )
    _store: SettingsStore
    _sleeper: Sleeper
    _settings: dict[Format, PlaybackSettings]  # those in force, for all to see
    _is_unread: bool  # the store may hold settings that nobody here knows of
    _asked: dict[Format, SettingsRequest]  # what was changed while it is unread
    _is_unsaved: bool
    _pending: asyncio.Event  # set while something is unread or unsaved
    _on_news: Callable[[], None]

    def __new__(
        cls,
        store: SettingsStore,
        sleeper: Sleeper,
        settings: dict[Format, PlaybackSettings],
        on_news: Callable[[], None],
    ) -> Self:
        """Create a saver of *settings*, which it brings up to date with *store*.

        Args:
            store: Where the settings are kept.
            sleeper: What waits between two tries.
            settings: The settings in force. A kind left out has the defaults.
            on_news: Called when a later try of :meth:`run` reads the settings or
                saves them. What :meth:`save` does is its caller's to announce.
        """
        self = super().__new__(cls)
        self._store = store
        self._sleeper = sleeper
        self._settings = settings
        self._is_unread = True
        self._asked = {}
        self._is_unsaved = False
        self._pending = asyncio.Event()
        self._on_news = on_news
        return self

    # None is the documented "everything is read and saved" answer.
    @property
    def warning(self) -> str | None:
        """Return the sentence saying what is still to be done, if anything is.

        A change that is not saved matters more than what could not be read.
        """
        if self._is_unsaved:
            return _UNSAVED
        return _UNREAD if self._is_unread else None

    def load(self) -> None:
        """Put the saved settings in force; if they cannot be read, :meth:`run` does."""
        self._catch_up()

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

    def save(self) -> None:
        """Save the settings now; when that fails, :meth:`run` tries again.

        Settings that could not be read before are read first, and the noted
        requests applied to them.
        """
        self._is_unsaved = True
        self._catch_up()

    async def run(self) -> None:
        """Try again for as long as a read or a save fails, and once at the end."""
        wait = _FIRST_RETRY_SECONDS
        try:
            while True:
                await self._pending.wait()
                await self._sleeper.sleep(wait)
                if self._catch_up():
                    self._on_news()
                wait = min(wait * 2, _LONGEST_RETRY_SECONDS)
                if not self._pending.is_set():
                    wait = _FIRST_RETRY_SECONDS
        finally:
            self._catch_up()

    def _catch_up(self) -> bool:
        """Read what is unread, save what is unsaved; return whether either worked."""
        was_unread, was_unsaved = self._is_unread, self._is_unsaved
        try:
            if self._is_unread:
                self._read()
            if self._is_unsaved:
                self._store.save(self._settings)
                self._is_unsaved = False
        except OSError as exc:
            # A save that fails right after the read worked has a reason of its own.
            if not self._pending.is_set() or was_unread != self._is_unread:
                deed = "read" if self._is_unread else "save"
                logger.warning(
                    "cannot %s the playback settings, retrying: %r", deed, exc
                )
            self._pending.set()
        else:
            if self._pending.is_set():
                logger.info("the playback settings are read and saved again")
            self._pending.clear()
        return (was_unread, was_unsaved) != (self._is_unread, self._is_unsaved)

    def _read(self) -> None:
        """Put the saved settings in force, with the noted requests applied.

        Raises:
            OSError: If they cannot be read now. Nothing changes then.
        """
        self._settings.update(self._store.load())
        for kind, asked in self._asked.items():
            kept = self._settings.get(kind, PlaybackSettings())
            self._settings[kind] = asked.applied_to(kept)
        self._asked = {}
        self._is_unread = False


@final
class PlaybackChoices:
    """Hold the settings of every kind of program, whatever plays."""

    __slots__ = ("_changes", "_on_speed", "_saver", "_settings", "_speeds")
    _settings: dict[Format, PlaybackSettings]  # a kind left out has the defaults
    _speeds: dict[Format, float]  # as last announced, for every kind
    _on_speed: Callable[[Format], None] | None  # None until a player follows it
    _changes: ChangeSignal | None  # None until the service attaches its signal
    _saver: SettingsSaver | None  # None while the choices are kept in memory only

    def __new__(cls) -> Self:
        """Create choices with every kind at the defaults."""
        self = super().__new__(cls)
        self._settings = {}
        self._speeds = self._current_speeds()
        self._on_speed = None
        self._changes = None
        self._saver = None
        return self

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the signal fired when a setting changes, or is saved late."""
        self._changes = changes

    def on_speed_change(self, callback: Callable[[Format], None]) -> None:
        """Call *callback* with each kind whose speed changes, whatever changed it."""
        self._on_speed = callback

    def keep_in(
        self, store: SettingsStore, sleeper: Sleeper
    ) -> Callable[[], Coroutine[object, object, None]]:
        """Take up the settings in *store*, and save every change there.

        Returns:
            The job that reads and saves again what could not be read or saved, for
            the daemon to run.
        """
        self._saver = SettingsSaver(store, sleeper, self._settings, self._announce)
        self._saver.load()
        self._speeds = self._current_speeds()
        return self._saver.run

    def of(self, kind: Format) -> PlaybackSettings:
        """Return the settings programs of *kind* play with."""
        return self._settings.get(kind, PlaybackSettings())

    # None is the documented "everything is read and saved" answer.
    @property
    def warning(self) -> str | None:
        """Return why the settings of some kind may not outlast a restart, if so."""
        return None if self._saver is None else self._saver.warning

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
                self._saver.save()
            self._announce()
        return SettingChange(self.of(request.kind), self.warning)

    def _announce(self) -> None:
        """Pass on each new speed, then say that a setting or its warning changed."""
        before, self._speeds = self._speeds, self._current_speeds()
        for kind, speed in self._speeds.items():
            if speed != before[kind] and self._on_speed is not None:
                self._on_speed(kind)
        if self._changes is not None:
            self._changes.emit()

    def _current_speeds(self) -> dict[Format, float]:
        """Return the speed each kind plays at."""
        return {kind: self.of(kind).speed for kind in Format}
