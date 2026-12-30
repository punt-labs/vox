"""``SettingsFile`` -- the playback settings as a JSON file."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.paths import config_dir
from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.core.types.programs.wire import JsonObject

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

__all__ = ["SettingsFile"]

logger = logging.getLogger(__name__)

_FILE_MODE = 0o600  # a personal setting, like the files beside it


@final
class SettingsFile:
    """One JSON object with the settings of each kind of program under its name."""

    __slots__ = ("_file",)
    _file: AtomicFile

    def __new__(cls, path: Path) -> Self:
        """Create a store over the file at *path*."""
        self = super().__new__(cls)
        self._file = AtomicFile(path)
        return self

    @classmethod
    def installed(cls) -> Self:
        """Return the store in the daemon's own config directory."""
        return cls(config_dir() / "playback-settings.json")

    def load(self) -> dict[Format, PlaybackSettings]:
        """Return the kinds that have saved settings.

        Damaged settings are logged and left out, since music must play without them.

        Raises:
            OSError: If the file is there and cannot be read now.
        """
        path = self._file.path
        try:
            saved = JsonObject.parse(path.read_text(encoding="utf-8"), path.name)
        except FileNotFoundError:
            return {}
        except ValueError as exc:
            logger.warning("cannot read the playback settings, using defaults: %r", exc)
            return {}
        settings: dict[Format, PlaybackSettings] = {}
        for kind in Format:
            try:
                found = saved.opt_built(kind.value, PlaybackSettings.from_wire)
            except ValueError as exc:
                logger.warning(
                    "cannot read the playback settings of %s, using defaults: %r",
                    kind.value,
                    exc,
                )
                continue
            if found is not None:
                settings[kind] = found
        return settings

    def save(self, settings: Mapping[Format, PlaybackSettings]) -> None:
        """Replace the file with *settings*, atomically.

        Raises:
            OSError: If it cannot be written.
        """
        record = {kind.value: chosen.to_dict() for kind, chosen in settings.items()}
        self._file.replace(f"{json.dumps(record)}\n", mode=_FILE_MODE)
