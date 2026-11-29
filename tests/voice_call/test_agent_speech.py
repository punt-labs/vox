"""Tests for :class:`AgentSpeech`: what the agent recently said, and earned."""

from __future__ import annotations

from punt_vox.voxd.voice_call.agent_speech import AgentSpeech


def test_a_sentence_the_agent_said_is_an_echo() -> None:
    speech: AgentSpeech[str] = AgentSpeech()
    speech.say("please say yes to go ahead now", [])
    assert speech.is_echo("say yes to go ahead")


def test_a_short_answer_is_never_an_echo() -> None:
    speech: AgentSpeech[str] = AgentSpeech()
    speech.say("say yes", [])
    assert not speech.is_echo("yes")


def test_retract_returns_what_the_last_reply_earned_and_forgets_its_words() -> None:
    speech: AgentSpeech[str] = AgentSpeech()
    speech.say("one two three four five", ["held"])
    assert speech.retract() == ["held"]
    assert not speech.is_echo("one two three four")


def test_retracting_twice_returns_nothing_the_second_time() -> None:
    speech: AgentSpeech[str] = AgentSpeech()
    speech.say("a b c d e", ["held"])
    speech.retract()
    assert speech.retract() == []
