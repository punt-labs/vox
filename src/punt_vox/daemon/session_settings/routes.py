"""The wire ops that read and change what a repo and its sessions go by."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.session_settings.handler import SessionSettingsHandler
from punt_vox.daemon.session_settings.nudge_handler import VibeNudgeHandler
from punt_vox.daemon.session_settings.settings import SessionSettings
from punt_vox.daemon.session_settings.view_handler import SessionViewHandler

if TYPE_CHECKING:
    from punt_vox.daemon.types import MessageHandler

__all__ = ["SettingsRoutes"]


@final
class SettingsRoutes:
    """The settings ops over one :class:`SessionSettings`, whose lock they share."""

    __slots__ = ("_settings",)

    _settings: SessionSettings

    def __new__(cls) -> Self:
        """Create the ops over the daemon's own settings."""
        self = super().__new__(cls)
        self._settings = SessionSettings()
        return self

    def handlers(self) -> dict[str, MessageHandler]:
        """Return the write, read and count ops by name."""
        return {
            "session_settings": SessionSettingsHandler(self._settings),
            "session_view": SessionViewHandler(self._settings),
            "vibe_nudge": VibeNudgeHandler(self._settings),
        }
