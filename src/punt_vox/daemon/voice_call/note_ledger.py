"""The numbered notes of a call, and which of them a later note replaced."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.voice_call.handoff_note import HandoffNote

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.handoff_note import NoteFields

__all__ = ["NoteLedger"]


@final
class NoteLedger:
    """Number each note in the order it was recorded."""

    __slots__ = ("_notes", "_superseded")
    _notes: list[HandoffNote]
    _superseded: set[int]

    def __new__(cls) -> Self:
        """Start with no notes."""
        self = super().__new__(cls)
        self._notes, self._superseded = [], set()
        return self

    def add(self, fields: NoteFields) -> HandoffNote:
        """Record a note, retire the one it replaces, and return it numbered."""
        note = HandoffNote(len(self._notes) + 1, fields)
        self._notes.append(note)
        if fields.supersedes is not None:
            self._superseded.add(fields.supersedes)
        return note

    def standing(self) -> tuple[HandoffNote, ...]:
        """Return the notes no later note replaced."""
        return tuple(n for n in self._notes if n.number not in self._superseded)
