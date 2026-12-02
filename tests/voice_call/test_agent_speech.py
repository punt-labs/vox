"""Tests for :class:`AgentSpeech`: what the agent recently said, by response."""

from __future__ import annotations

from punt_vox.voxd.voice_call.agent_speech import AgentSpeech


def test_a_sentence_the_agent_said_is_an_echo() -> None:
    speech = AgentSpeech()
    speech.say("r1", "please say yes to go ahead now")
    assert speech.is_echo("say yes to go ahead")


def test_a_short_answer_is_never_an_echo() -> None:
    speech = AgentSpeech()
    speech.say("r1", "say yes")
    assert not speech.is_echo("yes")


def test_a_reply_said_again_under_its_id_replaces_the_old_words() -> None:
    speech = AgentSpeech()
    speech.say("r1", "one two three four five")
    speech.say("r1", "one two")
    assert not speech.is_echo("one two three four")


def test_a_reply_with_no_id_still_counts_for_echo() -> None:
    speech = AgentSpeech()
    speech.say(None, "please say yes to go ahead now")
    assert speech.is_echo("say yes to go ahead")


def test_only_the_recent_replies_are_kept() -> None:
    speech = AgentSpeech()
    for n in range(10):
        speech.say(f"r{n}", f"reply number {n} here today")
    assert not speech.is_echo("reply number 0 here")
    assert speech.is_echo("reply number 9 here")
