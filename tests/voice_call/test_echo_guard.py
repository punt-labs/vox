"""Tests for :mod:`punt_vox.voxd.voice_call.echo_guard`."""

from __future__ import annotations

import pytest

from punt_vox.voxd.voice_call.echo_guard import EchoGuard
from punt_vox.voxd.voice_call.spoken_words import SpokenWords

_QUESTION = "Which worker would you like me to start on that?"
_SECOND = bytes(16_000 * 2)


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _guard() -> tuple[EchoGuard, _Clock]:
    clock = _Clock()
    return EchoGuard(clock), clock


@pytest.mark.parametrize(
    "heard",
    [
        "Which worker would you-",
        "which worker would you like me to start",
        "Which worker would you like me to start on that?",
        "witch worker would you like",
    ],
)
def test_a_start_or_near_match_of_the_utterance_is_an_echo(heard: str) -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION, None)
    assert guard.is_echo(heard)


@pytest.mark.parametrize(
    "heard",
    ["", "start a worker on that", "yes please", "No, the other repository"],
)
def test_the_callers_own_words_are_not_an_echo(heard: str) -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION, None)
    assert not guard.is_echo(heard)


def test_a_correction_of_the_agent_is_not_an_echo_of_it() -> None:
    guard, _ = _guard()
    guard.note_agent_text("Don't start the deployment now", None)
    assert not guard.is_echo("Start the deployment now")


def test_a_transcript_longer_than_the_utterance_is_not_an_echo() -> None:
    guard, _ = _guard()
    guard.note_agent_text("Start the deployment now", None)
    assert not guard.is_echo("Start the deployment now and then page the team")


def test_a_short_answer_that_starts_the_utterance_is_not_an_echo() -> None:
    guard, _ = _guard()
    guard.note_agent_text("Yes, I can start a worker for that.", None)
    assert not guard.is_echo("yes I")


def test_a_short_utterance_heard_whole_is_an_echo() -> None:
    guard, _ = _guard()
    guard.note_agent_text("Okay.", None)
    assert guard.is_echo("okay")


def test_nothing_is_an_echo_before_the_agent_has_spoken() -> None:
    guard, _ = _guard()
    assert not guard.is_echo(_QUESTION)


def test_an_echo_that_arrives_after_the_utterance_just_finished_is_dropped() -> None:
    guard, clock = _guard()
    guard.note_agent_text(_QUESTION, None)
    guard.note_audio(_SECOND)
    clock.now += 3.0  # the audio ended 2 s ago; transcription lags
    assert guard.is_echo(_QUESTION)


def test_each_utterance_expires_on_its_own() -> None:
    guard, clock = _guard()
    guard.note_agent_text("Shall I start the migration now.", None)
    clock.now += 3.9
    guard.note_agent_text("Which repository did you mean exactly.", None)
    clock.now += 1.0  # the first is 4.9 s old, the second 1.0 s
    assert not guard.is_echo("Shall I start the migration now.")
    assert guard.is_echo("Which repository did you mean exactly.")


def test_a_cut_reply_is_remembered_as_what_was_played() -> None:
    guard, _ = _guard()
    guard.note_agent_text("Based on the search results, it is Python.", "r1")
    guard.note_correction(
        "r1", "Based on the search results, it is Python.", "Based on the..."
    )
    assert not guard.is_echo("the search results it is Python")
    assert guard.is_echo("Based on the search")


def test_a_cut_reply_with_nothing_played_is_forgotten() -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION, "r1")
    guard.note_correction("r1", _QUESTION, "")
    assert not guard.is_echo("Which worker would you like")


def test_a_dropped_echo_absorbs_exactly_one_interruption() -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION, None)
    assert guard.is_echo("Which worker would you-")
    assert guard.absorbs_interruption()
    assert not guard.absorbs_interruption()


def test_a_dropped_echo_absorbs_an_interruption_only_for_a_moment() -> None:
    guard, clock = _guard()
    guard.note_agent_text(_QUESTION, None)
    assert guard.is_echo("Which worker would you-")
    clock.now += 10.0
    assert not guard.absorbs_interruption()


def test_a_dropped_echo_does_not_absorb_the_next_responses_interruption() -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION, None)
    assert guard.is_echo("Which worker would you-")
    guard.note_agent_text("A different reply altogether.", None)
    assert not guard.absorbs_interruption()


def test_an_interruption_with_no_echo_is_a_barge_in() -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION, None)
    assert not guard.is_echo("stop, wait")
    assert not guard.absorbs_interruption()


def test_an_interruption_before_the_echo_is_a_barge_in_the_echo_is_still_dropped() -> (
    None
):
    """The provider may send the interruption first; its order cannot be assumed."""
    guard, clock = _guard()
    guard.note_agent_text(_QUESTION, None)
    assert not guard.absorbs_interruption()
    clock.now += 2.0
    assert guard.is_echo("Which worker would you-")


def test_the_notice_is_due_once_on_the_third_echo() -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION, None)
    due = []
    for heard in (
        "Which worker would you like",
        "which worker would you like me to",
        "Which worker would you like me to start?",
        "Which worker would you-",
    ):
        assert guard.is_echo(heard)
        due.append(guard.take_notice())
    assert due == [False, False, True, False]


def test_a_caller_turn_between_echoes_restarts_the_count() -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION, None)
    for _ in range(2):
        guard.is_echo(_QUESTION)
    assert not guard.is_echo("no, the other repository please")
    guard.is_echo(_QUESTION)
    assert not guard.take_notice()


def test_identical_agent_replies_with_no_echo_are_not_a_loop() -> None:
    guard, _ = _guard()
    for _ in range(6):
        guard.note_agent_text(_QUESTION, None)
    guard.note_audio(_SECOND)
    assert not guard.take_notice()
    assert not guard.is_muted()
    assert not guard.absorbs_interruption()


def test_the_caller_is_ignored_while_the_agent_speaks_once_a_loop_is_found() -> None:
    guard, clock = _guard()
    guard.note_agent_text(_QUESTION, None)
    for _ in range(3):
        guard.is_echo(_QUESTION)
    assert not guard.is_muted()  # the agent is not speaking
    guard.note_audio(_SECOND * 2)
    assert guard.is_muted()
    clock.now += 3.5  # the audio and its tail are over
    assert not guard.is_muted()


def test_a_cut_ends_the_agent_speaking_so_the_caller_is_heard() -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION, None)
    for _ in range(3):
        guard.is_echo(_QUESTION)
    guard.note_audio(_SECOND * 5)
    assert guard.is_muted()
    guard.cut()
    assert not guard.is_muted()


def test_words_compare_without_case_or_punctuation() -> None:
    assert SpokenWords("Hello, World!") == SpokenWords("hello world")
    assert hash(SpokenWords("Hello, World!")) == hash(SpokenWords("hello world"))
    assert SpokenWords("hello").__eq__("hello") is NotImplemented
    assert not SpokenWords("...")


def test_audio_that_arrived_before_its_text_is_credited_to_the_utterance() -> None:
    guard, clock = _guard()
    guard.note_audio(_SECOND * 6)  # the reply's audio is ahead of its text
    guard.note_agent_text(_QUESTION, "r1")
    clock.now += 7.0  # past the text's own window, inside the audio's
    assert guard.is_echo("Which worker would you-")


def test_a_correction_edits_the_reply_it_names_not_the_newest_alike() -> None:
    guard, clock = _guard()
    guard.note_agent_text(_QUESTION, "r1")
    clock.now += 3.0
    guard.note_agent_text(_QUESTION, "r2")
    clock.now += 0.5
    guard.note_correction("r1", _QUESTION, "")  # r1 was never played
    clock.now += 1.5  # r1's window is over; r2's is not
    assert guard.is_echo("Which worker would you-")


def test_a_curly_apostrophe_is_the_same_word_as_a_straight_one() -> None:
    guard, _ = _guard()
    guard.note_agent_text("Don't start the deployment now", "r1")
    assert guard.is_echo("Don\u2019t start the deployment")
    assert SpokenWords("don\u2019t") == SpokenWords("don't")
