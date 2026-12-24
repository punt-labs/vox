"""The one writer of a repo's notify level, speak mode and vibe."""

from __future__ import annotations

from pathlib import Path
from typing import final

from punt_vox.core import dirs
from punt_vox.core.config import ConfigStore
from punt_vox.core.config_writer import Written
from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest

__all__ = ["SessionSettings"]


@final
class SessionSettings:
    """Apply one settings request to the settings files of the repo it names.

    The daemon alone writes these fields, and each request writes only the
    setting it names: a notify change never touches the speak mode, so a mute the
    user chose, or one inherited from another layer, stays until the user
    changes it.

    A settings file that cannot be read, or a value the files cannot hold, is a
    reply carrying the cause, with nothing written. Anything else that goes
    wrong is the daemon's fault and propagates.
    """

    __slots__ = ()

    def apply(self, request: SettingsRequest) -> SettingsReply:
        """Write the one setting *request* names, and say what landed."""
        root = Path(request.root)
        updates = request.change()

        def write() -> None:
            # Read first: a refused change must not seed the repo's config.
            ConfigStore.refuse_unreadable(dirs.find_config_dir(root))
            ConfigStore(dirs.writable_config_dir(root), start=root).write_fields(
                updates
            )

        written = Written.attempted(write)
        warning = "; ".join(written.notices) or None
        if written.error is not None:
            return SettingsReply(error=written.error, warning=warning)
        return SettingsReply(
            notify=request.notify,
            speak=request.speak,
            vibe=request.vibe,
            warning=warning,
        )
