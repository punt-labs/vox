"""The private copy of a call's handoff beside its trace, and how it is read back."""

from __future__ import annotations

import json
import logging
from itertools import chain
from typing import TYPE_CHECKING, Final, Self, cast, final

from punt_vox.daemon.voice_call.cursor_commit import CursorCommit

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["HandoffFile"]

logger = logging.getLogger(__name__)

_SUFFIX: Final = ".handoff.json"
_MAX_AGE_S: Final = 14 * 86_400.0
_STOPPED: Final = (
    "voxd stopped before the call ended; notes after the last write may be missing"
)


@final
class HandoffFile:
    """Rewrite one call's handoff atomically, so a crash never loses a note.

    The file holds what the person said and the asks the session wrote, never
    the brief's background. It is ``0600`` like the trace beside it.
    """

    __slots__ = ("_path",)
    _path: Path

    def __new__(cls, directory: Path, call_id: str) -> Self:
        """Name the file of ``call_id`` in ``directory`` without touching it."""
        self = super().__new__(cls)
        self._path = directory / f"call-{call_id}{_SUFFIX}"
        return self

    def write(self, document: dict[str, object]) -> None:
        """Replace the file with ``document``."""
        CursorCommit(self._path).write(json.dumps(document, ensure_ascii=False))

    @classmethod
    def read(cls, directory: Path, call_id: str) -> dict[str, object]:
        """Return the handoff of ``call_id`` as its seal left it.

        A file still ``collecting`` belongs to a call that no longer runs. It is
        the last snapshot a write reached the disk with, not proof of what was
        said: a later write may have failed. It reads as partial and marked a
        snapshot, with no ``stored`` claim either way, with the notes it holds,
        and every asked question it holds no answer for as not recorded (never
        as not discussed).

        Raises:
            ValueError: When no handoff was recorded for the call, or the file
                cannot be read.
        """
        path = cls(directory, call_id)._path
        try:
            document: object = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ValueError(f"no handoff was recorded for call {call_id}") from None
        except (OSError, ValueError):
            raise ValueError(f"the handoff of call {call_id} is not readable") from None
        if not isinstance(document, dict):
            raise ValueError(f"the handoff of call {call_id} is not readable")
        return cls._as_stopped(cast("dict[str, object]", document))

    @classmethod
    def prune(cls, directory: Path, *, now: float) -> None:
        """Delete the handoff files, and temp files a crash left, older than 14 days."""
        if not directory.is_dir():
            return
        # A write that died between its temp file and the rename leaves
        # ``.call-ID.handoff.json.RANDOM.tmp``: private notes with no reader.
        stale = chain(
            directory.glob(f"call-*{_SUFFIX}"),
            directory.glob(f".call-*{_SUFFIX}.*.tmp"),
        )
        for path in stale:
            try:
                if now - path.stat().st_mtime > _MAX_AGE_S:
                    path.unlink(missing_ok=True)
            except OSError as exc:
                # One stale file must not refuse every later call start.
                logger.warning(
                    "Handoff file %s not pruned (%s)", path.name, exc.strerror
                )

    @staticmethod
    def _as_stopped(document: dict[str, object]) -> dict[str, object]:
        asked = cast("list[dict[str, str]]", document.pop("asked", []))
        if document.get("status") != "collecting":
            return document
        answered = {
            a["question"] for a in cast("list[dict[str, str]]", document["answers"])
        }
        unresolved = cast("list[dict[str, str]]", document["unresolved"])
        answered |= {u["question"] for u in unresolved if "question" in u}
        missing = [
            {"question": q["question"], "ask": q["ask"], "why": "not recorded"}
            for q in asked
            if q["question"] not in answered
        ]
        document.pop("stored", None)
        return {
            **document,
            "status": "partial",
            "partial_reason": _STOPPED,
            # A snapshot, not a verdict on storage: no write is known to have
            # failed, so "stored" is left out rather than claimed either way.
            "snapshot": True,
            "unresolved": [*unresolved, *missing],
        }
