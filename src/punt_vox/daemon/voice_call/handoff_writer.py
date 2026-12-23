"""Rewrite a call's handoff file, and remember whether the last write worked."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.log_text import LogText

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.brief import CallBrief
    from punt_vox.daemon.voice_call.handoff_file import HandoffFile

__all__ = ["HandoffWriter"]

logger = logging.getLogger(__name__)


@final
class HandoffWriter:
    """Write the private file without ever costing the call a note.

    A failed write is logged with the call's id and remembered, so the handoff
    can tell the session its notes may not be on disk.
    """

    __slots__ = ("_asked", "_call_id", "_store", "_stored")
    _asked: list[dict[str, str]]  # What the brief asked: file readers need it.
    _call_id: str
    _store: HandoffFile
    _stored: bool  # False from a failed write until the next one works.

    def __new__(cls, brief: CallBrief, call_id: str, store: HandoffFile) -> Self:
        """Write ``call_id``'s handoff through ``store``, with ``brief``'s asks."""
        self = super().__new__(cls)
        self._asked = [{"question": q.id, "ask": q.ask} for q in brief.questions]
        self._call_id, self._store, self._stored = call_id, store, True
        return self

    @property
    def stored(self) -> bool:
        """Return whether the latest write reached the file."""
        return self._stored

    def write(self, document: dict[str, object]) -> None:
        """Replace the file with ``document``; a failure is logged, not raised."""
        try:
            # A write that lands is a stored handoff, whatever the last write did.
            self._store.write({**document, "asked": self._asked, "stored": True})
        except OSError as exc:
            self._stored = False
            logger.warning(
                "Handoff file of call %s not written (%s)",
                self._call_id,
                LogText(exc).failure(),
            )
        else:
            self._stored = True
