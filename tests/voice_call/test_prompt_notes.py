"""Tests for the persona and notes a call's prompt carries beyond its workers."""

from __future__ import annotations

from punt_vox.voxd.voice_call.brief import CallBrief
from punt_vox.voxd.voice_call.prompt_notes import PromptNotes
from punt_vox.voxd.voice_call.seed_text import SeedText
from punt_vox.voxd.voice_call.session_block import SessionBlock

from .fakes import snapshot

_SESSION = SessionBlock.from_snapshot(snapshot())


def test_a_fresh_call_carries_the_fresh_role_and_no_notes() -> None:
    notes = PromptNotes(None, None)
    assert (notes.role(), notes.text()) == (SeedText.ROLE, "")
    assert notes.persona_excess() == 0
    assert notes.session_bytes() == 0


def test_a_session_call_carries_the_session_persona_and_block() -> None:
    notes = PromptNotes(None, _SESSION)
    assert _SESSION is not None
    assert notes.role() == SeedText.SESSION_ROLE
    assert notes.text() == _SESSION.render()
    assert notes.session_bytes() == len(_SESSION.render().encode())
    assert notes.persona_excess() > 0


def test_a_briefed_session_call_puts_the_block_before_the_brief() -> None:
    brief = CallBrief.from_wire({"topic": "the importer database"})
    text = PromptNotes(brief, _SESSION).text()
    assert text.index("coding session you are continuing") < text.index("Notes from")
