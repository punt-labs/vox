"""The ``note_handoff`` client tool: how the agent records what the person said."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.voice_call.handoff_note import NoteFields
from punt_vox.daemon.voice_call.handoff_tool_spec import HandoffToolSpec
from punt_vox.daemon.voice_call.note_supersession import NoteSupersession
from punt_vox.daemon.voice_call.result_cache import ToolResultCache

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.call_outcome import CallOutcome
    from punt_vox.daemon.voice_call.handoff import Handoff

__all__ = ["HandoffTool"]

_NONE: Final = "there are no notes to take on this call"


@final
class HandoffTool:
    """Run ``note_handoff`` against a call's handoff, or refuse on an unbriefed call."""

    __slots__ = ("_handoff", "_superseded")
    _handoff: Handoff | None  # None: an unbriefed call, which takes no notes.
    _superseded: NoteSupersession

    def __new__(cls, handoff: Handoff | None) -> Self:
        """Bind the call's handoff, or none for an unbriefed call."""
        self = super().__new__(cls)
        self._handoff = handoff
        self._superseded = NoteSupersession()
        return self

    async def record(self, arguments: dict[str, object]) -> object:
        """Record the note at once, and return its number."""
        handoff = self._require()
        fields = NoteFields.read(arguments)
        note = handoff.record(fields)
        self._superseded.note(fields.question, self._key(arguments))
        unstored: dict[str, object] = (
            {} if handoff.wire()["stored"] else {"stored": False}
        )
        return {"status": "recorded", "note": note.number, **unstored}

    def take_retired(self) -> list[str]:
        """Return, once, the keys of notes a later note of their question replaced.

        A replay answers a re-ask after an interrupted call, so it must stand for
        the question's current state: an identical answer sent after the person
        postponed the question is a new submission, not a retry of the old one.
        """
        return self._superseded.take_retired()

    def go_live(self) -> None:
        """Start taking notes."""
        if self._handoff is not None:
            self._handoff.go_live()

    def seal(self, outcome: CallOutcome) -> None:
        """Seal the call's handoff; nothing to seal on an unbriefed call."""
        if self._handoff is not None:
            self._handoff.seal(outcome)

    def wire(self) -> dict[str, object] | None:
        """Return the handoff as the session reads it; ``None`` when unbriefed."""
        return None if self._handoff is None else self._handoff.wire()

    @staticmethod
    def identity(name: str, arguments: dict[str, object]) -> dict[str, object]:
        """Return what the result cache keys a request on: a note's trimmed fields."""
        return (
            NoteFields.identity(arguments)
            if name == HandoffToolSpec.NAME
            else arguments
        )

    @classmethod
    def _key(cls, arguments: dict[str, object]) -> str:
        name = HandoffToolSpec.NAME
        return ToolResultCache.key(name, cls.identity(name, arguments))

    def _require(self) -> Handoff:
        if self._handoff is None:
            raise ValueError(_NONE)
        return self._handoff
