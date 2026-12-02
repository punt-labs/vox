"""The ``note_handoff`` client tool: how the agent records what the person said."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.voxd.voice_call.handoff_note import NoteFields
from punt_vox.voxd.voice_call.handoff_tool_spec import HandoffToolSpec
from punt_vox.voxd.voice_call.result_cache import ToolResultCache

if TYPE_CHECKING:
    from punt_vox.voxd.voice_call.call_outcome import CallOutcome
    from punt_vox.voxd.voice_call.handoff import Handoff

__all__ = ["HandoffTool"]

_NONE: Final = "there are no notes to take on this call"


@final
class HandoffTool:
    """Run ``note_handoff`` against a call's handoff, or refuse on an unbriefed call."""

    __slots__ = ("_handoff", "_latest", "_retired")
    _handoff: Handoff | None  # None: an unbriefed call, which takes no notes.
    _latest: dict[str, str]  # Each question to the key of its latest recorded note.
    _retired: list[str]  # Keys of notes a later note of their question replaced.

    def __new__(cls, handoff: Handoff | None) -> Self:
        """Bind the call's handoff, or none for an unbriefed call."""
        self = super().__new__(cls)
        self._handoff = handoff
        self._latest, self._retired = {}, []
        return self

    @property
    def is_briefed(self) -> bool:
        """Return whether the call was started with a brief."""
        return self._handoff is not None

    async def record(self, arguments: dict[str, object]) -> object:
        """Record the note at once, and return its number."""
        handoff = self._require()
        fields = NoteFields.read(arguments)
        note = handoff.record(fields)
        self._supersede(fields, self._key(arguments))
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
        retired, self._retired = self._retired, []
        return retired

    def _supersede(self, fields: NoteFields, key: str) -> None:
        if fields.question is None:
            return
        old = self._latest.get(fields.question)
        if old is not None and old != key:
            self._retired.append(old)
        self._latest[fields.question] = key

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
