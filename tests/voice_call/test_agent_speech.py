"""Tests for :class:`AgentSpeech`: what the agent recently said, by response."""

from __future__ import annotations

from punt_vox.voxd.voice_call.agent_speech import AgentSpeech


def test_a_sentence_the_agent_said_is_an_echo() -> None:
    speech: AgentSpeech[str] = AgentSpeech()
    speech.say("r1", "please say yes to go ahead now", [])
    assert speech.is_echo("say yes to go ahead")


def test_a_short_answer_is_never_an_echo() -> None:
    speech: AgentSpeech[str] = AgentSpeech()
    speech.say("r1", "say yes", [])
    assert not speech.is_echo("yes")


def test_retract_returns_what_the_named_reply_earned_and_forgets_its_words() -> None:
    speech: AgentSpeech[str] = AgentSpeech()
    speech.say("r1", "one two three four five", ["held"])
    assert speech.retract("r1") == ["held"]
    assert not speech.is_echo("one two three four")


def test_retract_names_a_reply_that_is_not_the_latest() -> None:
    speech: AgentSpeech[str] = AgentSpeech()
    speech.say("r1", "a b c d e", ["first"])
    speech.say("r2", "f g h i j", ["second"])
    assert speech.retract("r1") == ["first"]
    assert speech.retract("r2") == ["second"]


def test_retracting_twice_or_an_unknown_reply_returns_nothing() -> None:
    speech: AgentSpeech[str] = AgentSpeech()
    speech.say("r1", "a b c d e", ["held"])
    speech.retract("r1")
    assert speech.retract("r1") == []
    assert speech.retract("never") == []


def test_a_reply_with_no_id_cannot_be_retracted_but_still_counts_as_said() -> None:
    speech: AgentSpeech[str] = AgentSpeech()
    speech.say(None, "please say yes to go ahead now", ["held"])
    assert speech.holds("say yes")
    assert speech.retract("anything") == []


def test_only_the_recent_replies_are_kept() -> None:
    speech: AgentSpeech[str] = AgentSpeech()
    for n in range(10):
        speech.say(f"r{n}", f"reply {n}", [str(n)])
    assert speech.retract("r0") == []
    assert speech.retract("r9") == ["9"]
