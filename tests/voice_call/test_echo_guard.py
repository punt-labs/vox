"""Tests for :mod:`punt_vox.voxd.voice_call.echo_guard`."""

from __future__ import annotations

import pytest

from punt_vox.voxd.voice_call.echo_guard import EchoGuard, SpokenWords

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
    guard.note_agent_text(_QUESTION)
    assert guard.is_echo(heard)


@pytest.mark.parametrize(
    "heard",
    ["", "start a worker on that", "yes please", "No, the other repository"],
)
def test_the_callers_own_words_are_not_an_echo(heard: str) -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION)
    assert not guard.is_echo(heard)


def test_a_short_answer_that_starts_the_utterance_is_not_an_echo() -> None:
    guard, _ = _guard()
    guard.note_agent_text("Yes, I can start a worker for that.")
    assert not guard.is_echo("yes I")


def test_a_short_utterance_heard_whole_is_an_echo() -> None:
    guard, _ = _guard()
    guard.note_agent_text("Okay.")
    assert guard.is_echo("okay")


def test_nothing_is_an_echo_before_the_agent_has_spoken() -> None:
    guard, _ = _guard()
    assert not guard.is_echo(_QUESTION)


def test_an_echo_that_arrives_after_the_utterance_just_finished_is_dropped() -> None:
    guard, clock = _guard()
    guard.note_agent_text(_QUESTION)
    guard.note_audio(_SECOND)
    clock.now += 3.0  # the audio ended 2 s ago; transcription lags
    assert guard.is_echo(_QUESTION)


def test_an_old_utterance_is_not_echoed_by_the_callers_words() -> None:
    guard, clock = _guard()
    guard.note_agent_text(_QUESTION)
    clock.now += 60.0
    assert not guard.is_echo(_QUESTION)


def test_a_dropped_echo_absorbs_exactly_one_interruption() -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION)
    assert guard.is_echo("Which worker would you-")
    assert guard.absorbs_interruption()
    assert not guard.absorbs_interruption()


def test_an_interruption_with_no_echo_is_a_barge_in() -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION)
    assert not guard.is_echo("stop, wait")
    assert not guard.absorbs_interruption()


def test_the_notice_comes_once_on_the_third_verbatim_repeat() -> None:
    guard, _ = _guard()
    notices = [guard.note_agent_text(_QUESTION) for _ in range(8)]
    assert notices == [False, False, False, True, False, False, False, False]


def test_repeats_ignore_case_and_punctuation() -> None:
    guard, _ = _guard()
    texts = [_QUESTION, _QUESTION.upper(), _QUESTION.rstrip("?"), _QUESTION]
    assert [guard.note_agent_text(text) for text in texts] == [False] * 3 + [True]


def test_a_different_utterance_restarts_the_count() -> None:
    guard, _ = _guard()
    for _ in range(3):
        guard.note_agent_text(_QUESTION)
    guard.note_agent_text("Something else entirely.")
    assert not guard.note_agent_text(_QUESTION)


def test_the_caller_is_heard_until_a_loop_is_found() -> None:
    guard, _ = _guard()
    guard.note_audio(_SECOND)
    assert not guard.is_muted()


def test_after_the_notice_the_caller_is_ignored_while_the_agent_speaks() -> None:
    guard, clock = _guard()
    for _ in range(4):
        guard.note_agent_text(_QUESTION)
    guard.note_audio(_SECOND * 2)
    assert guard.is_muted()
    assert guard.absorbs_interruption()
    clock.now += 3.5  # the audio and its tail are over
    assert not guard.is_muted()
    assert not guard.absorbs_interruption()


def test_words_compare_without_case_or_punctuation() -> None:
    assert SpokenWords("Hello, World!") == SpokenWords("hello world")
    assert hash(SpokenWords("Hello, World!")) == hash(SpokenWords("hello world"))
    assert SpokenWords("hello").__eq__("hello") is NotImplemented
