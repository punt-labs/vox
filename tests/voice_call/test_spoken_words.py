"""Tests for :mod:`punt_vox.daemon.voice_call.spoken_words`."""

from __future__ import annotations

import pytest

from punt_vox.daemon.voice_call.spoken_words import SpokenWords, Utterance

_LONG = "Schedule the deployment for Monday morning at the main office"


def test_words_ignore_case_punctuation_and_curly_apostrophes() -> None:
    assert SpokenWords("Don\N{RIGHT SINGLE QUOTATION MARK}t stop, now!") == SpokenWords(
        "don't stop now"
    )


def test_words_count_and_join() -> None:
    words = SpokenWords("Hello, big World")
    assert (len(words), str(words)) == (3, "hello big world")


def test_a_start_of_the_words_is_an_echo() -> None:
    assert SpokenWords("which worker would you").echoes(
        SpokenWords("Which worker would you like me to start")
    )


def test_a_short_phrase_must_match_every_word() -> None:
    said = SpokenWords("Start the deployment now")
    assert not SpokenWords("Stop the deployment now").echoes(said)


def test_a_transcript_too_short_to_tell_from_an_answer_must_match_whole() -> None:
    said = SpokenWords("Yes please do that")
    assert not SpokenWords("yes please").echoes(said)
    assert SpokenWords("yes please do that").echoes(said)


def test_words_past_the_said_text_are_refused_without_slack() -> None:
    said = SpokenWords("Based on the")
    assert not SpokenWords("Based on the search").echoes(said)


def test_words_past_a_cut_must_continue_the_whole_reply() -> None:
    cut = SpokenWords("Based on the")
    whole = SpokenWords("Based on the search results it is Python")
    assert SpokenWords("Based on the search").echoes(cut, 2, whole)
    assert not SpokenWords("Based on the outage").echoes(cut, 2, whole)


@pytest.mark.parametrize(
    "heard",
    [
        "Schedule the deployments for Monday morning at the main",  # a close spelling
        "Schedule a deployment for Monday morning at the main",  # a function word
    ],
)
def test_a_long_phrase_tolerates_a_recognizers_slip(heard: str) -> None:
    assert SpokenWords(heard).echoes(SpokenWords(_LONG))


@pytest.mark.parametrize(
    ("said", "heard"),
    [
        (_LONG, "Schedule the deployment for Friday afternoon at the main"),
        (_LONG, "Schedule the deployment for Sunday morning at the main office"),
        (
            "Open port 8080 on the staging server for the new release today",
            "Open port 8081 on the staging server for the new release today",
        ),
        (
            "Schedule the deployment for Tuesday morning at the main office",
            "Schedule the deployment for Thursday morning at the main office",
        ),
        (
            "Start three workers on the docs repository for the new release",
            "Start two workers on the docs repository for the new release",
        ),
    ],
)
def test_a_changed_content_word_is_not_an_echo(said: str, heard: str) -> None:
    assert not SpokenWords(heard).echoes(SpokenWords(said))


def test_aligned_scores_the_share_of_words_in_place() -> None:
    assert SpokenWords("a b c d").aligned(SpokenWords("a b x d")) == 0.75
    assert SpokenWords("").aligned(SpokenWords("a")) == 0.0


def test_a_cut_word_that_is_the_replys_own_stays() -> None:
    said = SpokenWords("I did not know the answer")
    assert str(SpokenWords("I did not").without_partial_last(said)) == "i did not"
    assert str(SpokenWords("I did no").without_partial_last(said)) == "i did"
    assert not SpokenWords("").without_partial_last(said)


def test_an_utterance_is_echoed_only_once_played_and_inside_its_window() -> None:
    said = Utterance(SpokenWords("which worker would you"), 10.0, None, 0.0)
    heard = SpokenWords("which worker would you")
    assert not said.is_echoed_by(heard, 1.0)  # no audio accepted yet
    played = said.played_until(10.0)
    assert played.is_echoed_by(heard, 9.0)
    assert not played.is_echoed_by(heard, 11.0)
    assert played.age(3.0) == 3.0


def test_an_utterance_remembers_the_whole_reply_when_cut_twice() -> None:
    said = Utterance(SpokenWords("a b c d e f"), 10.0, "r1", 0.0, is_played=True)
    once = said.cut_to(SpokenWords("a b c"))
    twice = once.cut_to(SpokenWords("a b"))
    assert twice.whole == SpokenWords("a b c d e f")
    assert twice.is_cut


def test_an_utterance_claims_the_interruption_it_was_given() -> None:
    said = Utterance(SpokenWords("a b c"), 10.0, None, 0.0)
    assert said.interrupted().is_interrupted
    assert not said.interrupted().claimed().is_interrupted


def test_a_word_past_the_whole_reply_is_the_callers_not_an_echo() -> None:
    cut = SpokenWords("Deploy to staging")
    whole = SpokenWords("Deploy to staging now")
    assert SpokenWords("Deploy to staging now").echoes(cut, 2, whole)
    assert not SpokenWords("Deploy to staging now? Wait").echoes(cut, 2, whole)


@pytest.mark.parametrize(
    ("heard", "said"),
    [
        ("set it to -20 degrees", "set it to 20 degrees"),
        ("set it to 20 degrees", "set it to -20 degrees"),
        ("set it to +20 degrees", "set it to 20 degrees"),
    ],
)
def test_a_changed_numeric_sign_is_not_an_echo(heard: str, said: str) -> None:
    assert not SpokenWords(heard).echoes(SpokenWords(said))


def test_a_hyphen_between_words_is_still_noise() -> None:
    assert SpokenWords("a well-known fact") == SpokenWords("a well known fact")
