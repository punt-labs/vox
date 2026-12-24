"""What voxd holds for each Claude Code session, kept across restarts."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.paths import user_state_dir
from punt_vox.core.types.programs.wire import JsonObject

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

__all__ = ["RETENTION_SECONDS", "SessionRecord", "SessionStore"]

# A session can be resumed days later, so what it holds outlives its end.
RETENTION_SECONDS: Final = 30 * 24 * 60 * 60

_FILE_MODE = 0o600


@final
@dataclass(frozen=True, slots=True)
class SessionRecord:
    """One session's prompts since its last vibe reminder."""

    turns: int = 0
    used: int = 0  # When the record was last written, in seconds since the epoch.

    @classmethod
    def from_record(cls, record: JsonObject) -> Self:
        """Read a stored record; a missing or mistyped field raises ``ValueError``."""
        return cls(turns=record.require_int("turns"), used=record.require_int("used"))

    def to_record(self) -> dict[str, object]:
        """Return the record as it is stored."""
        return {"turns": self.turns, "used": self.used}

    @property
    def is_empty(self) -> bool:
        """Return whether the record says no more than a missing one would."""
        return self.turns == 0

    def is_kept_at(self, now: int) -> bool:
        """Return whether the record is still worth storing at *now*."""
        return not self.is_empty and now - self.used < RETENTION_SECONDS


@final
class SessionStore:
    """One private file holding every session's record.

    Only a missing file means no sessions. One that cannot be read raises, so a
    write never replaces what other sessions hold with a single record. The
    owner serializes its calls.
    """

    __slots__ = ("_clock", "_file")

    _clock: Callable[[], float]
    _file: AtomicFile

    def __new__(cls, path: Path, clock: Callable[[], float] = time.time) -> Self:
        """Create a store over the file at *path*, dating records by *clock*."""
        self = super().__new__(cls)
        self._file = AtomicFile(path)
        self._clock = clock
        return self

    @classmethod
    def installed(cls) -> Self:
        """Return the store in the daemon's own state directory."""
        return cls(user_state_dir() / "sessions.json")

    def get(self, session: str) -> SessionRecord:
        """Return what *session* holds; a session never seen holds nothing.

        Raises:
            OSError: If the file cannot be read.
            ValueError: If the file does not hold session records.
        """
        return self._load().get(session, SessionRecord())

    def put(self, session: str, record: SessionRecord) -> None:
        """Store *record* for *session*, and forget sessions long unused.

        Raises:
            OSError: If the file cannot be read or written.
            ValueError: If the file does not hold session records.
        """
        now = int(self._clock())
        held = {**self._load(), session: replace(record, used=now)}
        self._save({name: kept for name, kept in held.items() if kept.is_kept_at(now)})

    def _load(self) -> dict[str, SessionRecord]:
        """Return every stored record by session."""
        try:
            text = self._file.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        name = self._file.path.name
        try:
            stored = JsonObject.parse(text, name)
        except json.JSONDecodeError as exc:
            msg = f"{name} is not valid JSON: {exc}"
            raise ValueError(msg) from exc
        records: dict[str, SessionRecord] = {}
        for item in stored.require_list("sessions"):
            entry = JsonObject.coerce(item, f"{name} session")
            records[entry.require_str("session")] = SessionRecord.from_record(entry)
        return records

    def _save(self, held: Mapping[str, SessionRecord]) -> None:
        """Replace the file with *held*."""
        entries = [{"session": name, **rec.to_record()} for name, rec in held.items()]
        self._file.replace(
            f"{json.dumps({'sessions': entries})}\n",
            mode=_FILE_MODE,
        )
