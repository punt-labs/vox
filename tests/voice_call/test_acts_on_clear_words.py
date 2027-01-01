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
        "Act at once when the person gives you a clear answer, choice, correction "
        "or instruction" in role
    )


def test_every_call_forbids_repeating_a_clear_word_as_a_question(role: str) -> None:
    assert "never repeat it back as a question" in role


def test_an_ordinal_or_a_letter_after_options_is_clear(role: str) -> None:
    assert '"the second one" or a letter is clear' in role


def test_a_singular_word_with_several_workers_running_is_asked_about(role: str) -> None:
    assert (
        "Right after the person asked for both, it is unclear: ask which one, or "
        "both, before stopping or steering any" in role
    )


def test_a_singular_word_about_the_one_just_spoken_of_is_clear(role: str) -> None:
    assert (
        'While two or more workers are running, "stop it" or "that one" is unclear '
        "unless the last thing you two spoke of was one worker or one option" in role
    )


def test_a_singular_word_never_stops_or_steers_several_workers(role: str) -> None:
    assert "Never stop or steer several workers on a singular word" in role
    assert '"Stop both" and "stop them" are clear' in role


def test_an_unclear_repository_or_option_may_be_asked_about(role: str) -> None:
    assert "which of several repositories or options they mean" in role


def test_an_unclear_target_is_asked_about_once_then_acted_on(role: str) -> None:
    assert "Ask once, then act on the reply" in role


def test_a_goodbye_is_ruled_on_in_one_place(role: str) -> None:
    assert role.count("goodbye") == 1


def test_a_workers_permission_still_needs_an_explicit_yes_or_no(role: str) -> None:
    assert "permission question still needs an explicit yes or no" in role
    assert "If the answer is ambiguous, ask yes or no again instead of steering" in role


def test_the_recap_is_a_statement_said_once() -> None:
    text = _flat(SeedText.CLARIFY)
    assert "give ONE short recap" in text
    assert "Say it once, as a statement: never ask whether it is right" in text
    assert "ask whether anything is wrong" not in text


def test_a_correction_replaces_the_note_and_gets_no_second_recap() -> None:
    text = _flat(SeedText.CLARIFY)
    assert (
        "If they correct something at any time, call note_handoff again with the "
        "corrected words and the number of the note it changes as supersedes, say "
        '"got it", and do not recap again' in text
    )


def test_a_goodbye_ends_a_briefed_call_at_any_point() -> None:
    text = _flat(SeedText.CLARIFY)
    assert (
        "If they say goodbye or ask you to end the call at any point, end it "
        "immediately, with no recap" in text
    )
