"""The rules a note must meet against the brief's questions and the notes so far."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.daemon.voice_call.handoff_note import NoteKind

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.brief import CallBrief
    from punt_vox.daemon.voice_call.handoff_note import HandoffNote, NoteFields

__all__ = ["check_note"]


def check_note(
    fields: NoteFields, brief: CallBrief, standing: tuple[HandoffNote, ...]
) -> None:
    """Raise why ``fields`` cannot be recorded, naming the valid choices.

    Args:
        fields: The note the agent sent.
        brief: What the call was asked to settle.
        standing: The notes no later note replaced.
    """
    _check_question(fields, brief)
    _check_choice(fields, brief)
    earlier = _earlier(fields, standing)
    if fields.kind is NoteKind.ANSWER:
        _check_unanswered(fields, standing, earlier)


def _check_question(fields: NoteFields, brief: CallBrief) -> None:
    if fields.kind is NoteKind.ANSWER and fields.question is None:
        raise ValueError("an answer names its question")
    if fields.question is None:
        return
    if fields.kind in {NoteKind.DECISION, NoteKind.INSTRUCTION}:
        raise ValueError("a decision or an instruction is not tied to a question")
    if brief.find(fields.question) is None:
        known = ", ".join(q.id for q in brief.questions)
        raise ValueError(f"no question {fields.question}; the questions are: {known}")


def _check_choice(fields: NoteFields, brief: CallBrief) -> None:
    if fields.choice is None:
        return
    if fields.kind is not NoteKind.ANSWER or fields.question is None:
        raise ValueError("only an answer carries a choice")
    brief.question(fields.question).require_offered(fields.choice)


def _earlier(
    fields: NoteFields, standing: tuple[HandoffNote, ...]
) -> HandoffNote | None:
    """Return the note ``fields`` replaces, or raise why it cannot."""
    if fields.supersedes is None:
        return None
    earlier = next((n for n in standing if n.number == fields.supersedes), None)
    if earlier is None:
        raise ValueError(f"there is no note {fields.supersedes} to change")
    _check_replaceable(earlier.number, earlier.fields, fields)
    return earlier


def _check_replaceable(number: int, old: NoteFields, new: NoteFields) -> None:
    if old.kind is not new.kind:
        raise ValueError(f"note {number} is a {old.kind}, not {_article(new.kind)}")
    if old.question != new.question:
        # Retiring it would report the other question as unanswered.
        raise ValueError(
            f"note {number} is about {old.question or 'no question'}, "
            f"not {new.question or 'no question'}"
        )


def _check_unanswered(
    fields: NoteFields,
    standing: tuple[HandoffNote, ...],
    earlier: HandoffNote | None,  # None: the note replaces nothing.
) -> None:
    latest = _last_word(fields.question, standing)
    if latest is None or latest is earlier:
        return
    if latest.fields.kind is NoteKind.ANSWER:
        raise ValueError(
            f"{fields.question} is already answered by note {latest.number}; "
            "pass supersedes to change it"
        )


def _last_word(
    question: str | None,  # None: a note about nothing asked.
    standing: tuple[HandoffNote, ...],
) -> HandoffNote | None:
    """Return the question's latest answer or deferral, or ``None`` before either.

    An answer after a deferral is the person's new word, not a second answer
    to change.
    """
    settling = {NoteKind.ANSWER, NoteKind.OPEN}
    notes = [n for n in standing if n.fields.question == question]
    return next((n for n in reversed(notes) if n.fields.kind in settling), None)


def _article(kind: NoteKind) -> str:
    return f"an {kind}" if kind.value[0] in "aeiou" else f"a {kind}"
