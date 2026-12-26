"""A note's fields are each one line a reader cannot see as two."""

from __future__ import annotations

import pytest

from punt_vox.daemon.voice_call.handoff_note import NoteFields

_BREAKS = ["\n", "\r", "\t", "\x00", "\x1b", "\x85", chr(0x2028), chr(0x2029)]


@pytest.mark.parametrize("breaker", _BREAKS)
def test_a_control_or_line_separator_is_refused(breaker: str) -> None:
    with pytest.raises(ValueError, match="text must be one line"):
        NoteFields.read({"kind": "decision", "text": f"a{breaker}b"})


def test_ordinary_words_and_punctuation_are_taken_as_they_are() -> None:
    words = "Postgres, for the importer (v2): yes!"
    assert NoteFields.read({"kind": "decision", "text": words}).text == words


@pytest.mark.parametrize("field", ["question", "choice"])
def test_the_refusal_names_the_field(field: str) -> None:
    note: dict[str, object] = {"kind": "answer", "text": "yes", field: "a\nb"}
    with pytest.raises(ValueError, match=f"{field} must be one line"):
        NoteFields.read(note)
