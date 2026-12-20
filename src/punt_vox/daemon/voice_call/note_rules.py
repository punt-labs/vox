"""The rules a note must meet against the brief's questions and the notes so far."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.voice_call.handoff_note import NoteKind

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.brief import CallBrief
    from punt_vox.daemon.voice_call.handoff_note import HandoffNote, NoteFields

__all__ = ["NoteRules"]


@final
class NoteRules:
    """Refuse a note the brief or the earlier notes cannot take, naming valid ones."""

    __slots__ = ("_brief", "_standing")
    _brief: CallBrief
    _standing: tuple[HandoffNote, ...]

    def __new__(cls, brief: CallBrief, standing: tuple[HandoffNote, ...]) -> Self:
        """Bind the brief and the notes no later note replaced."""
        self = super().__new__(cls)
        self._brief, self._standing = brief, standing
        return self

    def check(self, fields: NoteFields) -> None:
        """Raise why ``fields`` cannot be recorded."""
        self._check_question(fields)
        self._check_choice(fields)
        earlier = self._earlier(fields)
        if fields.kind is NoteKind.ANSWER:
            self._check_unanswered(fields, earlier)

    def _check_question(self, fields: NoteFields) -> None:
        if fields.kind is NoteKind.ANSWER and fields.question is None:
            raise ValueError("an answer names its question")
        if fields.question is None:
            return
        if fields.kind in {NoteKind.DECISION, NoteKind.INSTRUCTION}:
            raise ValueError("a decision or an instruction is not tied to a question")
        if self._brief.find(fields.question) is None:
            known = ", ".join(q.id for q in self._brief.questions)
            raise ValueError(
                f"no question {fields.question}; the questions are: {known}"
            )

    def _check_choice(self, fields: NoteFields) -> None:
        if fields.choice is None:
            return
        if fields.kind is not NoteKind.ANSWER or fields.question is None:
            raise ValueError("only an answer carries a choice")
        question = self._brief.question(fields.question)
        offered = [o.id for o in question.options]
        if not offered:
            raise ValueError(
                f"{question.id} offers no choices; give the answer in text"
            )
        if fields.choice not in offered:
            raise ValueError(
                f"{question.id} offers the choices {', '.join(offered)}; "
                f"not {fields.choice}"
            )

    def _earlier(self, fields: NoteFields) -> HandoffNote | None:
        """Return the note ``fields`` replaces, or raise why it cannot."""
        if fields.supersedes is None:
            return None
        earlier = next(
            (n for n in self._standing if n.number == fields.supersedes), None
        )
        if earlier is None:
            raise ValueError(f"there is no note {fields.supersedes} to change")
        self._check_replaceable(earlier.number, earlier.fields, fields)
        return earlier

    def _check_replaceable(self, number: int, old: NoteFields, new: NoteFields) -> None:
        if old.kind is not new.kind:
            raise ValueError(
                f"note {number} is a {old.kind}, not {self._article(new.kind)}"
            )
        if old.question != new.question:
            # Retiring it would report the other question as unanswered.
            raise ValueError(
                f"note {number} is about {old.question or 'no question'}, "
                f"not {new.question or 'no question'}"
            )

    def _check_unanswered(
        self, fields: NoteFields, earlier: HandoffNote | None
    ) -> None:
        # The question's latest answer or deferral stands: an answer after a
        # deferral is the person's new word, not a second answer to change.
        latest = next(
            (
                n
                for n in reversed(self._standing)
                if n.fields.question == fields.question
                and n.fields.kind in {NoteKind.ANSWER, NoteKind.OPEN}
            ),
            None,
        )
        if (
            latest is not None
            and latest.fields.kind is NoteKind.ANSWER
            and latest is not earlier
        ):
            raise ValueError(
                f"{fields.question} is already answered by note {latest.number}; "
                "pass supersedes to change it"
            )

    @staticmethod
    def _article(kind: NoteKind) -> str:
        return f"an {kind}" if kind.value[0] in "aeiou" else f"a {kind}"
