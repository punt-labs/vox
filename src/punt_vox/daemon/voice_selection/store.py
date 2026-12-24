"""Persist the daemon's desired voice selections without consulting providers."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.paths import config_dir
from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.core.types.voice_selection import VoiceTriple
from punt_vox.daemon.voice_selection.book import SelectionBook

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["SelectionStore"]

_FILE_MODE = 0o600  # a choice is a personal setting, like the keys beside it.


@final
class SelectionStore:
    """Keep all choices together so an unrelated write preserves offline repos.

    Only a missing file means no preferences. An unreadable or malformed one
    must not authorize sending speech to an automatically chosen provider.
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

    def load(self) -> SelectionBook:
        """Read saved intent; defer catalogue access to the requested scope."""
        try:
            text = self._file.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return SelectionBook()
        return self._parsed(text)

    def _parsed(self, text: str) -> SelectionBook:
        record = JsonObject.parse(text, self._file.path.name)
        default = record.opt_object("default")
        repos: dict[str, VoiceTriple] = {}
        for item in record.require_list("repos"):
            entry = JsonObject.coerce(item, "voice selection repo entry")
            repos[entry.require_str("repo")] = VoiceTriple.from_record(entry)
        return SelectionBook(
            None if default is None else VoiceTriple.from_record(default),
            repos,
            automatic=record.opt_bool("automatic") is True,
        )

    def save(self, book: SelectionBook) -> None:
        """Replace the stored choices atomically; an empty book removes the file."""
        if book.is_empty:
            self._file.path.unlink(missing_ok=True)
            return
        self._file.replace(f"{json.dumps(book.to_record())}\n", mode=_FILE_MODE)
