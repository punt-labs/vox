"""``PlaybackChoices`` -- how the user wants each kind of program played."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.playback_settings import (
    PlaybackSettings,
    SettingChange,
)

if TYPE_CHECKING:
    from punt_vox.core.types.programs.playback_settings import SettingsRequest
    from punt_vox.daemon.programs.change_signal import ChangeSignal

__all__ = ["PlaybackChoices"]


@final
class PlaybackChoices:
    """Hold the settings of every kind of program, whatever plays."""

    __slots__ = ("_changes", "_settings")
    _settings: dict[Format, PlaybackSettings]
    _changes: ChangeSignal | None  # None until the service attaches its signal

    def __new__(cls) -> Self:
        """Create choices with every kind at the defaults."""
        self = super().__new__(cls)
        self._settings = dict.fromkeys(Format, PlaybackSettings())
        self._changes = None
        return self

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the signal fired when a setting changes."""
        self._changes = changes

    def of(self, kind: Format) -> PlaybackSettings:
        """Return the settings programs of *kind* play with."""
        return self._settings[kind]

    def change(self, request: SettingsRequest) -> SettingChange:
        """Make the changes *request* names, and return every setting of its kind.

        Raises:
            ValueError: If the speed is not one a program can play at.
        """
        before = self._settings[request.kind]
        after = request.applied_to(before)
        if after != before:
            self._settings[request.kind] = after
            if self._changes is not None:
                self._changes.emit()
        return SettingChange(after)
