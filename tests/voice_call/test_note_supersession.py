"""A later note of a question retires the key of the one it replaces."""

from __future__ import annotations

from punt_vox.daemon.voice_call.note_supersession import NoteSupersession


def test_a_later_note_of_the_same_question_retires_the_earlier_key() -> None:
    notes = NoteSupersession()
    notes.note("db", "k1")
    notes.note("db", "k2")
    assert notes.take_retired() == ["k1"]


def test_retired_keys_are_taken_once() -> None:
    notes = NoteSupersession()
    notes.note("db", "k1")
    notes.note("db", "k2")
    notes.take_retired()
    assert notes.take_retired() == []


def test_the_same_key_twice_retires_nothing() -> None:
    notes = NoteSupersession()
    notes.note("db", "k1")
    notes.note("db", "k1")
    assert notes.take_retired() == []


def test_a_note_of_no_question_retires_nothing() -> None:
    notes = NoteSupersession()
    notes.note(None, "k1")
    notes.note(None, "k2")
    assert notes.take_retired() == []


def test_notes_of_different_questions_do_not_retire_each_other() -> None:
    notes = NoteSupersession()
    notes.note("db", "k1")
    notes.note("retry", "k2")
    assert notes.take_retired() == []
