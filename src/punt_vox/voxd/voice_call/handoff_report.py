"""Lay out a call's standing notes the way the session reads them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.voice_call.handoff_note import NoteKind

if TYPE_CHECKING:
    from punt_vox.voxd.voice_call.brief import CallBrief
    from punt_vox.voxd.voice_call.handoff_note import HandoffNote

__all__ = ["HandoffReport"]


@final
class HandoffReport:
    """Read the notes that still stand against the questions the brief asked."""

    __slots__ = ("_brief", "_discussed", "_notes")
    _brief: CallBrief
    _notes: tuple[HandoffNote, ...]
    _discussed: frozenset[str]

    def __new__(
        cls,
        brief: CallBrief,
        notes: tuple[HandoffNote, ...],
        discussed: frozenset[str],
    ) -> Self:
        """Bind the brief, the notes no later note replaced and the questions held.

        ``discussed`` names the questions of notes the call ended before it
        confirmed: they were talked about, so they are never "not discussed".
        """
        self = super().__new__(cls)
        self._brief, self._notes, self._discussed = brief, notes, discussed
        return self

    def answers(self) -> list[dict[str, object]]:
        """Return each answer with the ask and options copied from the brief."""
        found: list[dict[str, object]] = []
        for note in self._of(NoteKind.ANSWER):
            if note not in self._latest_per_question:
                continue
            question = self._brief.question(str(note.fields.question))
            found.append(
                {
                    "question": question.id,
                    "ask": question.ask,
                    "options": [{"id": o.id, "text": o.text} for o in question.options],
                    "choice": note.fields.choice,
                    "said": note.fields.text,
                }
            )
        return found

    def decisions(self) -> list[str]:
        """Return what the person settled that was not a question."""
        return [n.fields.text for n in self._of(NoteKind.DECISION)]

    def instructions(self) -> list[str]:
        """Return what the person wants done."""
        return [n.fields.text for n in self._of(NoteKind.INSTRUCTION)]

    def unanswered(self) -> list[str]:
        """Return the asked questions the person neither answered nor postponed."""
        settled = {n.fields.question for n in self._notes if n.fields.question}
        settled |= self._discussed
        return [q.id for q in self._brief.questions if q.id not in settled]

    def unresolved(self, *, sealed: bool) -> list[dict[str, object]]:
        """Return the postponed and open points, and once sealed the undiscussed."""
        # A question's latest answer or deferral decides: one answered after it
        # was deferred is no longer open, one deferred after it was answered no
        # longer has an answer to apply.
        items: list[dict[str, object]] = [
            self._open(note)
            for note in self._of(NoteKind.OPEN)
            if note.fields.question is None or note in self._latest_per_question
        ]
        if sealed:
            for question_id in self.unanswered():
                question = self._brief.question(question_id)
                items.append(
                    {
                        "question": question.id,
                        "ask": question.ask,
                        "why": "not discussed",
                    }
                )
        return items

    @property
    def _latest_per_question(self) -> tuple[HandoffNote, ...]:
        """Return the answers and deferrals that are the last word on a question."""
        latest = {
            n.fields.question: n
            for n in self._notes
            if n.fields.question is not None
            and n.fields.kind in {NoteKind.ANSWER, NoteKind.OPEN}
        }
        return tuple(latest.values())

    def _open(self, note: HandoffNote) -> dict[str, object]:
        if note.fields.question is None:
            return {"why": "open", "text": note.fields.text}
        question = self._brief.question(note.fields.question)
        return {"question": question.id, "ask": question.ask, "why": "deferred"}

    def _of(self, kind: NoteKind) -> list[HandoffNote]:
        return [n for n in self._notes if n.fields.kind is kind]
