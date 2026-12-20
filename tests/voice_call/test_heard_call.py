"""Tests for :mod:`punt_vox.daemon.voice_call.heard_call`."""

from __future__ import annotations

import json
from array import array
from pathlib import Path
from typing import TYPE_CHECKING, cast

from punt_vox.daemon.voice_agent.events import (
    AgentResponse,
    AgentResponseCorrection,
    Audio,
    UserTranscript,
)
from punt_vox.daemon.voice_call.echo_guard import EchoGuard
from punt_vox.daemon.voice_call.heard_call import HeardCall
from punt_vox.daemon.voice_call.mic_input import MicInput

if TYPE_CHECKING:
    from punt_vox.daemon.conversation_mode.mic_audio_source import MicAudioSource
    from punt_vox.daemon.voice_call.speaker import AgentSpeaker

_QUESTION = "Which worker would you like me to start on that?"
# A live call over open speakers with no echo cancellation, recorded by the
# provider spike: the mic transcribed the agent's own voice as the caller.
_OPEN_SPEAKERS = (
    Path(__file__).parents[2]
    / "spikes"
    / "vox-bst7-el-convai"
    / "results"
    / "trace_live_20260829T224035Z.jsonl"
)


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class _Speaker:
    """An AgentSpeaker double: accepts audio until the person cuts it."""

    def __init__(self) -> None:
        self.interrupted: list[int] = []

    async def play(self, audio: Audio) -> bool:
        return audio.event_id not in self.interrupted

    async def interrupt(self, event_id: int) -> None:
        self.interrupted.append(event_id)


def _speaker() -> tuple[_Speaker, AgentSpeaker]:
    fake = _Speaker()
    return fake, cast("AgentSpeaker", fake)


def _agent(text: str = _QUESTION) -> AgentResponse:
    return AgentResponse(text, 1, "r1")


async def _says(heard: HeardCall, speaker: AgentSpeaker, text: str = _QUESTION) -> None:
    """The agent says *text* and the speaker accepts a chunk of its audio."""
    heard.hear_agent(_agent(text))
    await heard.play(speaker, Audio(bytes(640), 1))


async def test_a_caller_turn_is_kept_when_it_is_not_the_agents_voice() -> None:
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    await _says(heard, speaker)
    assert heard.hear_caller(UserTranscript("start a worker on the docs", 2))
    assert heard.turns()[-1] == {"role": "user", "text": "start a worker on the docs"}


async def test_an_echo_of_the_agent_is_left_out_and_does_not_barge_in() -> None:
    heard = HeardCall(EchoGuard())
    fake, speaker = _speaker()
    await _says(heard, speaker)
    assert not heard.hear_caller(UserTranscript("Which worker would you-", 2))
    await heard.interrupt(speaker, 1)
    assert [turn["role"] for turn in heard.turns()] == ["agent"]
    assert fake.interrupted == []


async def test_an_interruption_with_no_echo_is_a_barge_in() -> None:
    heard = HeardCall(EchoGuard())
    fake, speaker = _speaker()
    await _says(heard, speaker)
    assert heard.hear_caller(UserTranscript("wait, stop", 2))
    await heard.interrupt(speaker, 1)
    assert fake.interrupted == [1]


async def test_the_third_echo_asks_the_agent_to_say_it_hears_itself() -> None:
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    await _says(heard, speaker)
    notices = []
    for _ in range(5):
        heard.hear_caller(UserTranscript(_QUESTION, None))
        notices.append(heard.take_notice())
    assert notices == [False, False, True, False, False]


async def test_repeated_replies_with_no_echo_never_mute_or_notify() -> None:
    heard = HeardCall(EchoGuard())
    fake, speaker = _speaker()
    for _ in range(4):
        heard.hear_agent(_agent())
    await heard.play(speaker, Audio(bytes(32_000), 1))
    await heard.interrupt(speaker, 1)
    assert not heard.take_notice()
    assert not heard.is_muted()
    assert fake.interrupted == [1]


async def test_the_caller_is_muted_while_the_agent_speaks_once_a_loop_is_found() -> (
    None
):
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    await _says(heard, speaker)
    for _ in range(3):
        heard.hear_caller(UserTranscript(_QUESTION, None))
    await heard.play(speaker, Audio(bytes(32_000), 1))
    assert heard.is_muted()


async def test_audio_the_speaker_drops_is_not_the_agent_speaking() -> None:
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    await speaker.interrupt(1)
    heard.hear_agent(_agent())
    for _ in range(3):
        heard.hear_caller(UserTranscript(_QUESTION, None))
    await heard.play(speaker, Audio(bytes(32_000), 1))
    assert not heard.is_muted()


async def test_a_flush_ends_the_agent_speaking() -> None:
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    await heard.play(speaker, Audio(bytes(32_000), 1))
    await heard.interrupt(speaker, 1)
    heard.hear_agent(_agent())
    for _ in range(3):
        heard.hear_caller(UserTranscript(_QUESTION, None))
    assert not heard.is_muted()


async def test_a_corrected_reply_is_echoed_by_what_was_played() -> None:
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    await _says(heard, speaker, "Based on the search results, it is Python.")
    await heard.interrupt(speaker, 1)  # the person cut in: the speaker flushed
    heard.hear_correction(
        AgentResponseCorrection(
            "Based on the search results, it is Python.",
            "Based on the...",
            1,
            "r1",
        )
    )
    assert not heard.hear_caller(UserTranscript("Based on the search...", None))
    assert heard.hear_caller(UserTranscript("the search results it is Python", None))


async def test_the_open_speaker_trace_is_dropped_as_echo_and_the_loop_is_found() -> (
    None
):
    """Replay a recorded open-speaker call.

    The recording delivers the interruption and the correction first and the
    final transcript of the echo about two seconds later. That order is what
    this fixture assumes; the provider's order is not guaranteed, so the
    guard matches the transcript against what was actually spoken, and the
    interruption is a barge-in unless an echo transcript was just dropped.
    """
    clock = _Clock()
    heard = HeardCall(EchoGuard(clock))
    fake, speaker = _speaker()
    kept: list[str] = []
    dropped: list[str] = []
    notices = 0
    barge_ins = 0
    for line in _OPEN_SPEAKERS.read_text().splitlines():
        event = cast("dict[str, object]", json.loads(line))
        clock.now = cast("float", event["ms"]) / 1000
        kind = event["type"]
        if kind == "agent_response":
            heard.hear_agent(AgentResponse(str(event["text"]), None, None))
        elif kind == "agent_response_correction":
            heard.hear_correction(
                AgentResponseCorrection(
                    str(event["original_agent_response"]),
                    str(event["corrected_agent_response"]),
                    cast("int", event["event_id"]),
                    str(event["response_id"]),
                )
            )
        elif kind == "interruption":
            before = len(fake.interrupted)
            await heard.interrupt(speaker, cast("int", event["event_id"]))
            barge_ins += len(fake.interrupted) - before
        elif kind == "audio":
            pcm = bytes(cast("int", event["bytes_b64"]) * 3 // 4)
            await heard.play(speaker, Audio(pcm, cast("int", event["event_id"])))
        elif kind == "user_transcript":
            text = str(event["text"])
            (kept if heard.hear_caller(UserTranscript(text, None)) else dropped).append(
                text
            )
            notices += heard.take_notice()
    assert "Let me search the code to see." in dropped
    assert dropped.count("Based on the search...") >= 4
    assert any(text.startswith("Huh? Yeah, I'm still here") for text in kept)
    assert notices == 1
    assert barge_ins > 0


async def test_a_correction_after_an_absorbed_interruption_keeps_the_played_text() -> (
    None
):
    """The speaker was not flushed, so the whole reply still plays and echoes."""
    heard = HeardCall(EchoGuard())
    fake, speaker = _speaker()
    text = "Based on the search results, it is Python."
    await _says(heard, speaker, text)
    assert not heard.hear_caller(UserTranscript("Based on the search", 2))
    await heard.interrupt(speaker, 1)  # absorbed: nothing flushed
    heard.hear_correction(AgentResponseCorrection(text, "Based on the...", 1, "r1"))
    assert fake.interrupted == []
    assert not heard.hear_caller(UserTranscript("Based on the search results it is", 3))


async def test_an_unflushed_reply_keeps_its_whole_text_in_the_report() -> None:
    """The queued reply finished playing, so the status keeps every word heard."""
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    text = "Based on the search results, it is Python."
    await _says(heard, speaker, text)
    assert not heard.hear_caller(UserTranscript("Based on the search", 2))
    await heard.interrupt(speaker, 1)  # absorbed: nothing flushed
    heard.hear_correction(AgentResponseCorrection(text, "Based on the...", 1, "r1"))
    assert heard.turns()[0] == {"role": "agent", "text": text}


async def test_a_flushed_reply_is_reported_as_the_person_heard_it() -> None:
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    text = "Based on the search results, it is Python."
    await _says(heard, speaker, text)
    await heard.interrupt(speaker, 1)
    heard.hear_correction(AgentResponseCorrection(text, "Based on the...", 1, "r1"))
    assert heard.turns()[0] == {"role": "agent", "text": "Based on the..."}


async def test_an_absorbed_interruption_names_why() -> None:
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    await _says(heard, speaker)
    assert not heard.hear_caller(UserTranscript("Which worker would you-", 2))
    assert await heard.interrupt(speaker, 1) == "paired"


async def test_a_barge_in_is_not_absorbed() -> None:
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    await _says(heard, speaker)
    assert await heard.interrupt(speaker, 1) is None


async def test_the_caller_speaking_lifts_the_loop_mute() -> None:
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    await _says(heard, speaker)
    for _ in range(3):
        heard.hear_caller(UserTranscript(_QUESTION, None))
    await heard.play(speaker, Audio(bytes(32_000), 1))
    assert heard.is_muted()
    assert heard.hear_caller(UserTranscript("start a worker on the docs", 2))
    assert not heard.is_muted()


async def test_a_declared_headset_has_no_echo_to_watch_for() -> None:
    mic = MicInput.from_wire({"echo_control": "headset"}, cast("MicAudioSource", None))
    heard = HeardCall.for_input(mic)
    _, speaker = _speaker()
    await _says(heard, speaker)
    assert heard.hear_caller(UserTranscript("Which worker would you-", 2))


async def test_an_aec_microphone_is_watched_for_echo() -> None:
    mic = MicInput.from_wire({"echo_control": "aec"}, cast("MicAudioSource", None))
    heard = HeardCall.for_input(mic)
    _, speaker = _speaker()
    await _says(heard, speaker)
    assert not heard.hear_caller(UserTranscript("Which worker would you-", 2))


async def test_a_caller_speaking_over_the_loop_mute_is_heard() -> None:
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    await _says(heard, speaker)
    for _ in range(3):
        heard.hear_caller(UserTranscript(_QUESTION, None))
    await heard.play(speaker, Audio(bytes(32_000), 1))
    assert heard.is_muted()
    assert heard.admits(bytes(640)) == ()  # silence stays held back
    chunks = [array("h", [8000 + n] * 320).tobytes() for n in range(12)]
    admitted = [heard.admits(chunk) for chunk in chunks]
    assert admitted[:9] == [()] * 9
    assert admitted[9] == tuple(chunks[:10])  # the chunks that proved it come too
    assert admitted[10] == (chunks[10],)
    assert not heard.is_muted()


async def test_a_late_correction_still_applies_to_the_reply_that_was_cut() -> None:
    heard = HeardCall(EchoGuard())
    _, speaker = _speaker()
    text = "Based on the search results, it is Python."
    await _says(heard, speaker, text)
    await heard.interrupt(speaker, 1)  # r1 was flushed
    heard.hear_agent(AgentResponse("Shall I look at the tests now.", 2, "r2"))
    heard.hear_correction(AgentResponseCorrection(text, "Based on the...", 1, "r1"))
    assert heard.turns()[0] == {"role": "agent", "text": "Based on the..."}
