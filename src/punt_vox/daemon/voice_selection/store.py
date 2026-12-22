"""The file that keeps the daemon's voice choices across restarts."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.paths import config_dir
from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.core.types.voice_selection import VoiceTriple
from punt_vox.core.voice_choice import UnbackedChoiceError, VoiceChoice
from punt_vox.daemon.voice_selection.book import SelectionBook

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.voice_catalogue import VoiceCatalogue

__all__ = ["SelectionStore"]

logger = logging.getLogger(__name__)

_FILE_MODE = 0o600  # a choice is a personal setting, like the keys beside it.


@final
class SelectionStore:
    """One JSON file holding the machine default and each repo's choice.

    The daemon alone writes it. A stored triple the catalogue says it can no
    longer back (a voice withdrawn, a model dropped) and a file that is not the
    expected JSON are logged and read as absent, so the daemon chooses again
    instead of holding a triple that breaks its invariants. A fault in
    reading the file, or in fetching a roster to check a triple, is not that
    verdict: it propagates and the file is left as it was.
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

    def load(self, catalogue: VoiceCatalogue) -> SelectionBook:
        """Return the stored choices; an empty book when none is usable.

        Text that is not UTF-8 or not the expected JSON is logged and read as
        absent.

        Raises:
            OSError: If the file exists and cannot be read.
            Exception: Whatever the catalogue raises while fetching a roster.
        """
        name = self._file.path.name
        entries = self._entries(self._text(), name)
        choices = self._backed_all(catalogue, entries, name)
        return SelectionBook(
            choices.pop(None, None),
            {repo: choice for repo, choice in choices.items() if repo is not None},
        )

    def _text(self) -> str:
        """Return the file's text; empty when it is absent or is not UTF-8."""
        try:
            return self._file.read()
        except UnicodeDecodeError as exc:  # undecodable text reads as no file
            logger.warning(
                "ignoring stored voice selection %s: %s", self._file.path.name, exc
            )
            return ""

    def save(self, book: SelectionBook) -> None:
        """Replace the stored choices atomically; an empty book removes the file."""
        if book.is_empty:
            self._file.path.unlink(missing_ok=True)
            return
        self._file.replace(f"{self._document(book)}\n", mode=_FILE_MODE)

    @staticmethod
    def _document(book: SelectionBook) -> str:
        default = None if book.default is None else book.default.triple().to_record()
        repos = [{"repo": r, **c.triple().to_record()} for r, c in book.repos.items()]
        return json.dumps({"default": default, "repos": repos})

    @staticmethod
    def _entries(text: str, name: str) -> dict[str | None, VoiceTriple]:
        """Return the triple stored for the default (``None``) and for each repo.

        Text that is not the expected JSON is logged and read as empty.
        """
        if not text:
            return {}
        try:
            return SelectionStore._parsed(JsonObject.parse(text, name), name)
        except ValueError as exc:  # bad JSON, a missing or mistyped field
            logger.warning("ignoring stored voice selection %s: %s", name, exc)
            return {}

    @staticmethod
    def _parsed(record: JsonObject, name: str) -> dict[str | None, VoiceTriple]:
        found: dict[str | None, VoiceTriple] = {}
        if (default := record.opt_object("default")) is not None:
            found[None] = VoiceTriple.from_record(default)
        for item in record.require_list("repos"):
            entry = JsonObject.coerce(item, f"{name} repo entry")
            found[entry.require_str("repo")] = VoiceTriple.from_record(entry)
        return found

    @staticmethod
    def _backed_all(
        catalogue: VoiceCatalogue,
        entries: dict[str | None, VoiceTriple],
        name: str,
    ) -> dict[str | None, VoiceChoice]:
        return {
            key: choice
            for key, triple in entries.items()
            if (choice := SelectionStore._backed(catalogue, key, triple, name))
            is not None
        }

    @staticmethod
    def _backed(
        catalogue: VoiceCatalogue, key: str | None, triple: VoiceTriple, name: str
    ) -> VoiceChoice | None:  # None: the catalogue no longer backs the triple.
        try:
            return VoiceChoice.from_triple(catalogue, triple)
        except UnbackedChoiceError as exc:
            where = "default" if key is None else key
            logger.warning(
                "dropping stored voice choice for %r in %s: %s", where, name, exc
            )
            return None
