"""The daemon's own words for a note the person is asked to confirm."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.voxd.voice_call.brief import CallBrief
    from punt_vox.voxd.voice_call.handoff_note import HandoffNote, NoteFields

__all__ = ["NoteReadBack"]


@final
class NoteReadBack:
    """Read back everything of a note the session will act on, not only its words.

    A yes covers what is read: the question the note answers, the option it
    picks and the note it replaces all change what the session does, so each
    is spoken in the brief's or the ledger's own words, never the model's.
    """

    __slots__ = ("_brief", "_standing")
    _brief: CallBrief
    _standing: tuple[HandoffNote, ...]

    def __new__(cls, brief: CallBrief, standing: tuple[HandoffNote, ...]) -> Self:
        """Read against the brief and the notes that stand."""
        self = super().__new__(cls)
        self._brief, self._standing = brief, standing
        return self

    def of(self, fields: NoteFields) -> str:
        """Return what the agent must read aloud for the note ``fields``."""
        return f"{self.substance(fields)} Say yes to record it."

    def substance(self, fields: NoteFields) -> str:
        """Return the part of the read-back a yes covers: the note, not the invitation.

        A person who says yes over the closing invitation has heard all of this.
        """
        sentence = self._sentence(fields.text)
        parts = [f"Record this {fields.kind.value} for the session: {sentence}"]
        if fields.question is not None:
            parts.append(self._question(fields))
        if fields.supersedes is not None:
            parts.append(self._replaced(fields.supersedes))
        return " ".join(parts)

    @staticmethod
    def _sentence(text: str) -> str:
        """Return ``text`` as a sentence: a stop is added only when it has none."""
        return text if text.endswith((".", "!", "?")) else f"{text}."

    def _question(self, fields: NoteFields) -> str:
        question = self._brief.question(str(fields.question))
        said = f'It is about the question "{question.ask}".'
        option = next((o for o in question.options if o.id == fields.choice), None)
        if option is None:
            return said
        return f'{said} It picks option {option.id}, "{option.text}".'

    def _replaced(self, number: int) -> str:
        old = next((n for n in self._standing if n.number == number), None)
        if old is None:
            return f"It replaces note {number}."
        return f'It replaces note {number}, which said: "{old.fields.text}".'
