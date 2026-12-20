"""The ``note_handoff`` tool as the agent is told about it."""

from __future__ import annotations

from typing import ClassVar, Final, final

from punt_vox.daemon.voice_agent.contracts import ClientTool
from punt_vox.daemon.voice_call.handoff_note import NoteFields, NoteKind

__all__ = ["HandoffToolSpec"]


@final
class HandoffToolSpec:
    """The name and schema of ``note_handoff``, registered on every call."""

    NAME: Final = "note_handoff"
    TOOL: ClassVar[ClientTool] = ClientTool(
        NAME,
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
