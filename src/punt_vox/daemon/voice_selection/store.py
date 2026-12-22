"""The file that keeps the daemon's voice choice across restarts."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.paths import config_dir
from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.core.voice_choice import VoiceChoice

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.voice_catalogue import VoiceCatalogue

__all__ = ["SelectionStore"]

logger = logging.getLogger(__name__)

_FILE_MODE = 0o600  # a choice is a personal setting, like the keys beside it.


@final
class SelectionStore:
    """One JSON file holding the one chosen provider, model and voice.

    The daemon alone writes it. A file the catalogue can no longer back (a
    voice withdrawn, a model dropped, an unreadable file) is logged and read
    as empty, so the daemon chooses a default instead of holding a triple that
    breaks its invariants.
    """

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
        return cls(config_dir() / "voice-selection.json")

    def load(self, catalogue: VoiceCatalogue) -> VoiceChoice | None:
        """Return the stored choice, or ``None`` when there is no usable one.

        ``None`` is the empty store, the state before any selection.
        """
        path = self._file.path
        try:
            text = self._file.read()
            if not text:
                return None
            record = JsonObject.parse(text, path.name)
            return VoiceChoice(
                catalogue,
                record.require_str("provider"),
                record.require_str("model"),
                record.require_str("voice"),
            )
        except ValueError as exc:  # bad JSON, a missing field, an unbacked triple
            logger.warning("ignoring stored voice selection %s: %s", path.name, exc)
            return None

    def save(self, choice: VoiceChoice) -> None:
        """Replace the stored choice atomically."""
        triple = choice.triple()
        text = json.dumps(
            {"provider": triple.provider, "model": triple.model, "voice": triple.voice}
        )
        self._file.replace(f"{text}\n", mode=_FILE_MODE)

    def clear(self) -> None:
        """Remove the stored choice; a store with none stays empty."""
        self._file.path.unlink(missing_ok=True)
