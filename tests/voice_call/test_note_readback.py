"""Tests for :class:`NoteReadBack`: the daemon's words for a note to confirm."""

from __future__ import annotations

from punt_vox.voxd.voice_call.brief import CallBrief
from punt_vox.voxd.voice_call.handoff_note import NoteFields, NoteKind
from punt_vox.voxd.voice_call.note_readback import NoteReadBack

_ASK = (
    "Thread 1: should the stale cache result fix go in now, the way Devin "
    "suggests, with a failing test first?"
)
_BRIEF = CallBrief.from_wire(
    {
        "topic": "Open review threads on vox PR 806",
        "questions": [
            {
                "id": "t1",
                "ask": _ASK,
                "options": [{"id": "A", "text": "Fix it now as Devin suggests"}],
            }
        ],
    }
)
_TEXT = "We should fix that. Sounds like that's how it should work."


def _answer(text: str) -> NoteFields:
    return NoteFields(NoteKind.ANSWER, text, "t1", "A", None)


def test_the_real_calls_readback_has_one_sentence_stop_after_the_note() -> None:
    said = NoteReadBack(_BRIEF, ()).of(_answer(_TEXT))
    assert said == (
        "Record this answer for the session: We should fix that. Sounds like "
        "that's how it should work. It is about the question "
        f'"{_ASK}". It picks option A, "Fix it now as Devin suggests". '
        "Say yes to record it."
    )
    assert ".." not in said


def test_a_note_that_ends_without_a_stop_gets_one() -> None:
    said = NoteReadBack(_BRIEF, ()).of(_answer("Postgres for sure"))
    assert said.startswith("Record this answer for the session: Postgres for sure. It")


def test_a_note_that_ends_in_a_question_mark_or_exclamation_keeps_it_alone() -> None:
    for text in ("Why not?", "Do it now!"):
        said = NoteReadBack(_BRIEF, ()).of(_answer(text))
        assert f"session: {text} It" in said
        assert text + "." not in said
