"""Tests for :mod:`punt_vox.daemon.voice_call.echo_guard`."""

from __future__ import annotations

import pytest

from punt_vox.daemon.voice_call.echo_guard import EchoGuard
from punt_vox.daemon.voice_call.echo_match import EchoMatch
from punt_vox.daemon.voice_call.reply_correction import ReplyCorrection
from punt_vox.daemon.voice_call.spoken_words import SpokenWords

_QUESTION = "Which worker would you like me to start on that?"
_SECOND = bytes(16_000 * 2)
_CHUNK = bytes(640)  # 20 ms


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _say(guard: EchoGuard, text: str, response_id: str | None) -> None:
    """The agent says *text* and the speaker accepts a chunk of its audio."""
    guard.note_agent_text(text, response_id)
    guard.note_audio(_CHUNK)


def _guard() -> tuple[EchoGuard, _Clock]:
    clock = _Clock()
    return EchoGuard(clock), clock


@pytest.mark.parametrize(
    "heard",
    [
        "Which worker would you-",
        "which worker would you like me to start",
        "Which worker would you like me to start on that?",
        "Which worker would you like me to starts on that",
    ],
)
def test_a_start_or_near_match_of_the_utterance_is_an_echo(heard: str) -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, None)
    assert guard.is_echo(heard)


@pytest.mark.parametrize(
    "heard",
    ["", "start a worker on that", "yes please", "No, the other repository"],
)
def test_the_callers_own_words_are_not_an_echo(heard: str) -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, None)
    assert not guard.is_echo(heard)


def test_a_correction_of_the_agent_is_not_an_echo_of_it() -> None:
    guard, _ = _guard()
    _say(guard, "Don't start the deployment now", None)
    assert not guard.is_echo("Start the deployment now")


def test_a_transcript_longer_than_the_utterance_is_not_an_echo() -> None:
    guard, _ = _guard()
    _say(guard, "Start the deployment now", None)
    assert not guard.is_echo("Start the deployment now and then page the team")


def test_a_short_answer_that_starts_the_utterance_is_not_an_echo() -> None:
    guard, _ = _guard()
    _say(guard, "Yes, I can start a worker for that.", None)
    assert not guard.is_echo("yes I")


def test_a_short_utterance_heard_whole_is_an_echo() -> None:
    guard, _ = _guard()
    _say(guard, "Okay.", None)
    assert guard.is_echo("okay")


def test_nothing_is_an_echo_before_the_agent_has_spoken() -> None:
    guard, _ = _guard()
    assert not guard.is_echo(_QUESTION)


def test_an_echo_that_arrives_after_the_utterance_just_finished_is_dropped() -> None:
    guard, clock = _guard()
    _say(guard, _QUESTION, None)
    guard.note_audio(_SECOND)
    clock.now += 3.0  # the audio ended 2 s ago; transcription lags
    assert guard.is_echo(_QUESTION)


def test_each_utterance_expires_on_its_own() -> None:
    guard, clock = _guard()
    _say(guard, "Shall I start the migration now.", None)
    clock.now += 3.9
    _say(guard, "Which repository did you mean exactly.", None)
    clock.now += 1.0  # the first is 4.9 s old, the second 1.0 s
    assert not guard.is_echo("Shall I start the migration now.")
    assert guard.is_echo("Which repository did you mean exactly.")


def test_a_cut_reply_is_remembered_as_what_was_played() -> None:
    guard, _ = _guard()
    _say(guard, "Based on the search results, it is Python.", "r1")
    guard.note_correction(
        ReplyCorrection(
            "r1", "Based on the search results, it is Python.", "Based on the..."
        )
    )
    assert not guard.is_echo("the search results it is Python")
    assert guard.is_echo("Based on the search")


def test_a_cut_reply_with_nothing_played_is_forgotten() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, "r1")
    guard.note_correction(ReplyCorrection("r1", _QUESTION, ""))
    assert not guard.is_echo("Which worker would you like")


def test_a_dropped_echo_absorbs_exactly_one_interruption() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, None)
    assert guard.is_echo("Which worker would you-")
    assert guard.absorbs_interruption()
    assert not guard.absorbs_interruption()


def test_a_dropped_echo_absorbs_an_interruption_only_for_a_moment() -> None:
    guard, clock = _guard()
    _say(guard, _QUESTION, None)
    assert guard.is_echo("Which worker would you-")
    clock.now += 10.0
    assert not guard.absorbs_interruption()


def test_a_dropped_echo_does_not_absorb_the_next_responses_interruption() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, None)
    assert guard.is_echo("Which worker would you-")
    _say(guard, "A different reply altogether.", None)
    assert not guard.absorbs_interruption()


def test_an_interruption_with_no_echo_is_a_barge_in() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, None)
    assert not guard.is_echo("stop, wait")
    assert not guard.absorbs_interruption()


def test_an_interruption_before_the_echo_is_a_barge_in_the_echo_is_still_dropped() -> (
    None
):
    """The provider may send the interruption first; its order cannot be assumed."""
    guard, clock = _guard()
    _say(guard, _QUESTION, None)
    assert not guard.absorbs_interruption()
    clock.now += 2.0
    assert guard.is_echo("Which worker would you-")


def test_the_notice_is_due_once_on_the_third_echo() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, None)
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
    _say(guard, _QUESTION, None)
    for _ in range(2):
        guard.is_echo(_QUESTION)
    assert not guard.is_echo("no, the other repository please")
    guard.is_echo(_QUESTION)
    assert not guard.take_notice()


def test_identical_agent_replies_with_no_echo_are_not_a_loop() -> None:
    guard, _ = _guard()
    for _ in range(6):
        _say(guard, _QUESTION, None)
    guard.note_audio(_SECOND)
    assert not guard.take_notice()
    assert not guard.is_muted()
    assert not guard.absorbs_interruption()


def test_the_caller_is_ignored_while_the_agent_speaks_once_a_loop_is_found() -> None:
    guard, clock = _guard()
    _say(guard, _QUESTION, None)
    for _ in range(3):
        guard.is_echo(_QUESTION)
    clock.now += 1.5  # the one accepted chunk and its tail are over
    assert not guard.is_muted()  # the agent is not speaking
    guard.note_audio(_SECOND * 2)
    assert guard.is_muted()
    clock.now += 3.5  # the audio and its tail are over
    assert not guard.is_muted()


def test_a_cut_ends_the_agent_speaking_so_the_caller_is_heard() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, None)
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
    _say(guard, _QUESTION, "r1")
    clock.now += 7.0  # past the text's own window, inside the audio's
    assert guard.is_echo("Which worker would you-")


def test_a_correction_edits_the_reply_it_names_not_the_newest_alike() -> None:
    guard, clock = _guard()
    _say(guard, _QUESTION, "r1")
    clock.now += 3.0
    _say(guard, _QUESTION, "r2")
    clock.now += 0.5
    guard.note_correction(ReplyCorrection("r1", _QUESTION, ""))  # r1 was never played
    clock.now += 1.5  # r1's window is over; r2's is not
    assert guard.is_echo("Which worker would you-")


def test_a_curly_apostrophe_is_the_same_word_as_a_straight_one() -> None:
    guard, _ = _guard()
    _say(guard, "Don't start the deployment now", "r1")
    assert guard.is_echo("Don\u2019t start the deployment")
    assert SpokenWords("don\u2019t") == SpokenWords("don't")


def test_a_short_phrase_with_one_word_changed_is_not_an_echo() -> None:
    guard, _ = _guard()
    _say(guard, "Start the deployment now", None)
    assert not guard.is_echo("Stop the deployment now")


def test_a_long_phrase_tolerates_a_recognizer_error() -> None:
    guard, _ = _guard()
    _say(guard, "Which worker would you like me to start on that", None)
    assert guard.is_echo("Which worker would you like me to starts on that")


def test_an_interruption_that_came_first_leaves_no_window_for_the_next_one() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, "r1")
    assert not guard.absorbs_interruption()  # the provider's own, first
    assert guard.is_echo("Which worker would you-")
    assert not guard.absorbs_interruption()  # a real barge-in, not the stale window


def test_a_reply_the_speaker_accepted_no_audio_for_is_not_matched() -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION, "r1")  # its audio was all refused
    for _ in range(3):
        assert not guard.is_echo(_QUESTION)
    assert not guard.take_notice()


def test_an_echo_reports_how_it_matched_without_the_words() -> None:
    guard, clock = _guard()
    _say(guard, _QUESTION, "r1")
    clock.now += 1.5
    assert guard.is_echo("Which worker would you-")
    assert guard.last_match == EchoMatch(4, 10, 1.0, 1.5)


def test_a_second_echo_arms_its_own_interruption() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, "r1")
    assert guard.is_echo("Which worker would you-")
    assert guard.absorbs_interruption()  # the first echo is paired
    assert guard.is_echo("Which worker would you like")
    assert guard.absorbs_interruption()  # the second echo has its own


def test_a_correction_ending_in_a_complete_word_keeps_that_word() -> None:
    guard, _ = _guard()
    _say(guard, "I did not know the answer to that", "r1")
    guard.note_correction(
        ReplyCorrection("r1", "I did not know the answer to that", "I did not...")
    )
    assert not guard.is_echo("I did too")
    assert guard.is_echo("I did not")


def test_a_late_echo_does_not_swallow_a_real_barge_in() -> None:
    guard, clock = _guard()
    _say(guard, _QUESTION, "r1")
    clock.now += 0.5
    assert not guard.absorbs_interruption()  # the provider flagged it first
    clock.now += 2.5  # the echo transcript is more than two seconds behind
    assert guard.is_echo("Which worker would you-")
    clock.now += 1.0
    assert not guard.absorbs_interruption()  # the caller, cutting in for real


def test_an_interruption_is_absorbed_for_the_echo_it_follows() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, "r1")
    assert guard.is_echo("Which worker would you-")
    assert guard.absorbs_interruption() == "paired"


def test_an_interruption_is_absorbed_while_the_loop_mutes_the_caller() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, "r1")
    for _ in range(3):
        guard.is_echo(_QUESTION)
    guard.absorbs_interruption()  # the third echo's own, paired
    assert guard.absorbs_interruption() == "muted"


def test_the_caller_speaking_lifts_the_loop_mute() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, "r1")
    for _ in range(3):
        guard.is_echo(_QUESTION)
    guard.note_audio(_SECOND * 5)
    assert guard.is_muted()
    assert not guard.is_echo("start a worker on the docs")
    assert not guard.is_muted()


def test_a_late_echo_of_an_earlier_reply_cannot_hide_the_next_barge_in() -> None:
    guard, clock = _guard()
    _say(guard, _QUESTION, "r1")
    assert not guard.absorbs_interruption()  # r1 was cut
    clock.now += 1.0
    _say(guard, "Shall I start the migration on staging now.", "r2")
    clock.now += 0.5
    assert guard.is_echo("Which worker would you-")  # r1, heard late
    assert not guard.absorbs_interruption()  # the caller cutting in on r2


def test_the_opening_audio_of_the_next_reply_does_not_revive_the_last() -> None:
    guard, clock = _guard()
    _say(guard, _QUESTION, "r1")
    clock.now += 2.0  # r1 finished playing; its window is still open
    guard.note_audio(_CHUNK)  # the next reply starts; its text is not here yet
    clock.now += 3.0  # past the window r1 had on its own
    assert not guard.is_echo("Which worker would you-")


def test_words_past_a_cut_must_continue_the_reply() -> None:
    guard, _ = _guard()
    text = "Based on the search results, it is Python."
    _say(guard, text, "r1")
    guard.note_correction(ReplyCorrection("r1", text, "Based on the..."))
    assert not guard.is_echo("Based on the outage")
    assert guard.is_echo("Based on the search")


def test_a_changed_instruction_in_a_long_phrase_is_not_an_echo() -> None:
    guard, _ = _guard()
    _say(guard, "Schedule the deployment for Monday morning at the main office", "r1")
    assert not guard.is_echo("Schedule the deployment for Friday afternoon at the main")


def test_a_recognizer_slip_in_a_long_phrase_is_still_an_echo() -> None:
    guard, _ = _guard()
    _say(guard, "Schedule the deployment for Monday morning at the main office", "r1")
    assert guard.is_echo("Schedule the deployments for Monday morning at the main")


def test_an_empty_chunk_does_not_mark_a_reply_played() -> None:
    guard, _ = _guard()
    guard.note_agent_text(_QUESTION, "r1")
    guard.note_audio(b"")
    assert not guard.is_echo(_QUESTION)


def test_a_new_reply_is_not_played_by_the_last_replys_audio() -> None:
    guard, clock = _guard()
    _say(guard, "Shall I start the migration on staging now.", "r1")
    guard.note_audio(_SECOND * 3)  # r1 is still playing
    clock.now += 0.5
    guard.note_agent_text(_QUESTION, "r2")  # no audio of its own yet
    assert not guard.is_echo(_QUESTION)


def test_a_correction_names_its_reply_by_id_before_any_newer_text() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, "r1")
    guard.note_agent_text(_QUESTION, None)  # the same words, newer, unplayed
    guard.note_correction(ReplyCorrection("r1", _QUESTION, ""))  # r1 was never played
    assert not guard.is_echo(_QUESTION)


def test_lifting_the_mute_clears_the_interruption_the_echo_awaited() -> None:
    guard, _ = _guard()
    _say(guard, _QUESTION, "r1")
    assert guard.is_echo(_QUESTION)  # drops the echo and awaits its interruption
    guard.lift_mute()  # the caller spoke: the echoes were not a loop
    assert not guard.absorbs_interruption()  # a real barge-in flushes
