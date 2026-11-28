"""The ``note_handoff`` client tool: how the agent records what the person said."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, ClassVar, Final, Self, final

from punt_vox.voxd.voice_agent.contracts import ClientTool
from punt_vox.voxd.voice_call.handoff_note import NoteFields, NoteKind
from punt_vox.voxd.voice_call.result_cache import ToolResultCache

if TYPE_CHECKING:
    from punt_vox.voxd.voice_call.call_outcome import CallOutcome
    from punt_vox.voxd.voice_call.handoff import Handoff

__all__ = ["HandoffTool"]

_NAME: Final = "note_handoff"
_NONE: Final = "there are no notes to take on this call"


@final
class HandoffTool:
    """Run ``note_handoff`` against a call's handoff, or refuse on an unbriefed call."""

    NAME: ClassVar[str] = _NAME
    TOOL: ClassVar[ClientTool] = ClientTool(
        _NAME,
        "Record one thing the person said on a call started from a coding "
        "session: an answer to one of its questions, a decision, an instruction, "
        "or a point left open. Use the person's own words.",
        {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": [kind.value for kind in NoteKind],
                    "description": "answer, decision, instruction or open",
                },
                "text": {
                    "type": "string",
                    "description": (
                        "The person's words, or one faithful sentence "
                        f"(at most {NoteFields.TEXT_CHARS} characters)"
                    ),
                },
                "question": {
                    "type": "string",
                    "description": (
                        "The id of the question: required for an answer, "
                        "optional for open (a postponed question)"
                    ),
                },
                "choice": {
                    "type": "string",
                    "description": "The offered option id, when the answer picks one",
                },
                "supersedes": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "The note number the person has now changed",
                },
            },
            "required": ["kind", "text"],
        },
    )

    __slots__ = ("_handoff",)
    _handoff: Handoff | None  # None: an unbriefed call, which takes no notes.

    def __new__(cls, handoff: Handoff | None) -> Self:
        """Bind the call's handoff, or none for an unbriefed call."""
        self = super().__new__(cls)
        self._handoff = handoff
        return self

    @property
    def is_briefed(self) -> bool:
        """Return whether the call was started with a brief."""
        return self._handoff is not None

    def check(self, arguments: dict[str, object]) -> None:
        """Raise why the note cannot be recorded; nothing is recorded."""
        self._require().validate(NoteFields.read(arguments))

    async def record(self, arguments: dict[str, object]) -> object:
        """Record the note and return its number."""
        note = self._require().record(NoteFields.read(arguments))
        return {"status": "recorded", "note": note.number}

    def arrived(self, name: str, arguments: dict[str, object]) -> None:
        """Note, before anything answers it, that the agent sent a note."""
        if name == _NAME and self._handoff is not None:
            self._handoff.receive(self._key(arguments), arguments)

    def settled(self, name: str, arguments: dict[str, object], result: str) -> None:
        """Forget a note's arrival once answered, unless the answer holds it."""
        if name == _NAME and self._handoff is not None:
            held = json.loads(result).get("status") == "awaiting_confirmation"
            self._handoff.settle(self._key(arguments), held=held)

    def declined(self, key: str) -> None:
        """Forget a held note the person said no to."""
        if self._handoff is not None:
            self._handoff.decline(key)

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
    def _key(arguments: dict[str, object]) -> str:
        return ToolResultCache.key(_NAME, arguments)

    def _require(self) -> Handoff:
        if self._handoff is None:
            raise ValueError(_NONE)
        return self._handoff
