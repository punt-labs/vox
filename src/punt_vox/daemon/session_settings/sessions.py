"""What voxd holds for each Claude Code session, kept across restarts."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import replace
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.paths import user_state_dir
from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.daemon.session_settings.session_record import SessionRecord

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from punt_vox.core.types.session_view import SessionView

__all__ = ["SessionStore"]

logger = logging.getLogger(__name__)

_FILE_MODE = 0o600


@final
class SessionFile:
    """One private file holding every session's record.

    Only a missing file means no sessions. One that cannot be read raises, so a
    write never replaces what other sessions hold with a single record.
    """

    __slots__ = ("_file",)

    _file: AtomicFile

    def __new__(cls, path: Path) -> Self:
        """Name the file at *path*; it is read on each load."""
        self = super().__new__(cls)
        self._file = AtomicFile(path)
        return self

    def load(self, now: int) -> dict[str, SessionRecord]:
        """Return by session every stored record not yet forgotten at *now*.

        Raises:
            OSError: If the file cannot be read.
            ValueError: If the file does not hold session records.
        """
        path = self._file.path
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        records = SessionFile._records(text, path.name)
        return {name: rec for name, rec in records.items() if rec.is_kept_at(now)}

    @staticmethod
    def _records(text: str, name: str) -> dict[str, SessionRecord]:
        """Return every record in *text*, the content of the file called *name*."""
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

    def save(self, held: Mapping[str, SessionRecord]) -> None:
        """Replace the file with *held*; a failed write raises ``OSError``."""
        entries = [{"session": name, **rec.to_record()} for name, rec in held.items()]
        self._file.replace(
            f"{json.dumps({'sessions': entries})}\n",
            mode=_FILE_MODE,
        )


@final
class SessionStore:
    """Every session's record. The owner serializes its calls."""

    __slots__ = ("_clock", "_file")

    _clock: Callable[[], float]
    _file: SessionFile

    def __new__(cls, path: Path, clock: Callable[[], float] = time.time) -> Self:
        """Create a store over the file at *path*, dating records by *clock*."""
        self = super().__new__(cls)
        self._file = SessionFile(path)
        self._clock = clock
        return self

    @classmethod
    def installed(cls) -> Self:
        """Return the store in the daemon's own state directory."""
        return cls(user_state_dir() / "sessions.json")

    def get(self, session: str) -> SessionRecord:
        """Return what *session* holds; one never seen, or forgotten, holds nothing.

        Raises:
            OSError: If the file cannot be read.
            ValueError: If the file does not hold session records.
        """
        held = self._file.load(int(self._clock()))
        return held.get(session, SessionRecord())

    def put(self, session: str, record: SessionRecord) -> None:
        """Store *record* for *session*, and forget sessions long unused.

        Raises:
            OSError: If the file cannot be read or written.
            ValueError: If the file does not hold session records.
        """
        now = int(self._clock())
        fresh = replace(record, used=now)
        held = self._file.load(now)
        held.pop(session, None)
        self._file.save({**held, session: fresh} if fresh.is_kept_at(now) else held)

    def seen(self, session: str, default: SessionView) -> SessionView:
        """Return *default* as *session* sees it, with its own vibe over it.

        Records that cannot be read leave the default, and are named in the view.
        """
        try:
            held = self._file.load(int(self._clock()))
        except (OSError, ValueError) as exc:
            logger.warning("session settings unreadable: %s", exc)
            return replace(default, unreadable=default.unreadable or str(exc))
        return held.get(session, SessionRecord()).seen(default)

    def count(self, session: str, record: SessionRecord, turns: int) -> None:
        """Store *turns* as the count of *session*, which holds *record*.

        An unchanged count is written once a day, so a session in use is kept.

        Raises:
            OSError: If the file cannot be read or written.
            ValueError: If the file does not hold session records.
        """
        if turns != record.turns or record.is_ageing_at(int(self._clock())):
            self.put(session, replace(record, turns=turns))
