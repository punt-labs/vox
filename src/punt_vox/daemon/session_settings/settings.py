"""The one writer of a repo's notify level and speak mode."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import ClassVar, final

from punt_vox.core import dirs
from punt_vox.core.config import ConfigStore
from punt_vox.core.config_writer import ConfigWriter
from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest

__all__ = ["SessionSettings"]


@final
class SessionSettings:
    """Apply a notify or speak request to the settings files of the repo it names.

    The daemon alone writes these two fields, so the rule that ties them
    together lives here once: turning notify on also turns speech on, but only
    while no layer of the repo's settings has chosen a speak mode. After a user
    chose chimes, a later notify change leaves that choice alone.

    A settings file that cannot be read, or a value the files cannot hold, is a
    reply carrying the cause, with nothing written. Anything else that goes
    wrong is the daemon's fault and propagates.
    """

    __slots__ = ()

    # One change at a time: the speech rule reads the files and then writes, so
    # two requests interleaving could overwrite a mute with the speech a notify
    # change derived from the unmuted state it read first.
    _WRITE_LOCK: ClassVar[threading.Lock] = threading.Lock()

    def apply(self, request: SettingsRequest) -> SettingsReply:
        """Write the one setting *request* names, and say what landed."""
        root = Path(request.root)
        updates: dict[str, str] = {}

        def write() -> None:
            with SessionSettings._WRITE_LOCK:
                # Read first: a refused change must not seed the repo's config.
                ConfigStore.refuse_unreadable(dirs.find_config_dir(root))
                store = ConfigStore(dirs.writable_config_dir(root), start=root)
                updates.update(SessionSettings._changes(request, store))
                store.write_fields(updates)

        written = ConfigWriter.attempted(write)
        warning = "; ".join(written.notices) or None
        if written.error is not None:
            return SettingsReply(error=written.error, warning=warning)
        return SettingsReply(
            notify=updates.get("notify"), speak=updates.get("speak"), warning=warning
        )

    @staticmethod
    def _changes(request: SettingsRequest, store: ConfigStore) -> dict[str, str]:
        """Return the fields *request* writes, speech included when it follows."""
        if request.speak is not None:
            return {"speak": request.speak}
        if request.notify is None:  # unreachable: the request names one field
            return {}
        changes = {"notify": request.notify}
        if request.notify == "n":
            return changes
        # Lenient: an unreadable file outside the repo's own layers must not stop
        # the change; the repo's own files were refused above.
        if store.read_field("speak") is None:
            changes["speak"] = "y"
        return changes
