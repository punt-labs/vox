"""The prompt tells the agent to act on a clear word and never to ask for it again.

These tests prove what the prompt says. Only a real call proves what the agent does.
"""

from __future__ import annotations

import pytest

from punt_vox.daemon.voice_call.seed_text import SeedText


def _flat(text: str) -> str:
    return " ".join(text.split())


@pytest.fixture(params=[SeedText.ROLE, SeedText.SESSION_ROLE], ids=["fresh", "session"])
def role(request: pytest.FixtureRequest) -> str:
    return _flat(str(request.param))


def test_every_call_acts_at_once_on_what_the_person_clearly_says(role: str) -> None:
    assert (
        "Act at once on a clear answer, choice, correction, instruction or goodbye"
        in role
    )


def test_every_call_forbids_repeating_a_clear_word_as_a_question(role: str) -> None:
    assert "never repeat it back as a question" in role


def test_an_ordinal_or_a_letter_after_options_is_clear(role: str) -> None:
    assert '"the second one" or a letter is clear' in role


def test_a_doubtful_target_is_asked_about_once_then_acted_on(role: str) -> None:
    assert "could equally mean two workers or two options" in role
    assert "ask once which one, then act on the reply" in role


def test_a_workers_permission_still_needs_an_explicit_yes_or_no(role: str) -> None:
    assert "permission question still needs an explicit yes or no" in role
    assert "If the answer is ambiguous, ask yes or no again instead of steering" in role


def test_the_recap_never_holds_back_a_note_or_the_goodbye() -> None:
    text = _flat(SeedText.CLARIFY)
    assert "give ONE short recap" in text
    assert "The notes already stand, so never wait for a yes" in text


def test_a_goodbye_ends_a_briefed_call_at_any_point() -> None:
    text = _flat(SeedText.CLARIFY)
    assert "If they say goodbye or ask you to end the call at any point" in text
