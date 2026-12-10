"""Tests for :mod:`punt_vox.voxd.voice_call.heard_call`."""

from __future__ import annotations

from punt_vox.voxd.voice_agent.events import AgentResponse, UserTranscript
from punt_vox.voxd.voice_call.heard_call import HeardCall

_QUESTION = "Which worker would you like me to start on that?"


def _agent(text: str = _QUESTION) -> AgentResponse:
    return AgentResponse(text, 1, "r1")


def test_a_caller_turn_is_kept_when_it_is_not_the_agents_voice() -> None:
    heard = HeardCall()
    heard.hear_agent(_agent())
    assert heard.hear_caller(UserTranscript("start a worker on the docs", 2))
    assert heard.turns()[-1] == {"role": "user", "text": "start a worker on the docs"}


def test_an_echo_of_the_agent_is_left_out_and_does_not_barge_in() -> None:
    heard = HeardCall()
    heard.hear_agent(_agent())
    assert not heard.hear_caller(UserTranscript("Which worker would you-", 2))
    assert [turn["role"] for turn in heard.turns()] == ["agent"]
    assert not heard.is_barge_in()


def test_an_interruption_with_no_echo_is_a_barge_in() -> None:
    heard = HeardCall()
    heard.hear_agent(_agent())
    assert heard.hear_caller(UserTranscript("wait, stop", 2))
    assert heard.is_barge_in()


def test_the_third_repeat_asks_the_agent_to_say_it_hears_itself() -> None:
    heard = HeardCall()
    notices = [heard.hear_agent(_agent()) for _ in range(5)]
    assert notices == [False, False, False, True, False]


def test_the_caller_is_muted_while_the_agent_speaks_once_a_loop_is_found() -> None:
    heard = HeardCall()
    assert not heard.is_muted()
    for _ in range(4):
        heard.hear_agent(_agent())
    heard.note_audio(bytes(32_000))
    assert heard.is_muted()
