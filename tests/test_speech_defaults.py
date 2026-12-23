"""SpeechDefaults fills what a speech request leaves unset from the held choice."""

from __future__ import annotations

import pytest
from _speech_defaults import FixedChoice

from punt_vox.core.types.no_voice_error import NoVoiceAvailableError
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_selection import VoiceTriple
from punt_vox.daemon.voice_selection.speech_defaults import SpeechDefaults

_HELD = VoiceTriple("elevenlabs", "eleven_v3", "matilda")


async def _filled(spec: SynthesisSpec) -> SynthesisSpec:
    return await SpeechDefaults(FixedChoice(_HELD)).fill(spec)


@pytest.mark.asyncio
async def test_a_request_naming_nothing_takes_the_held_choice() -> None:
    spec = await _filled(SynthesisSpec())

    assert (spec.provider, spec.model, spec.voice) == (
        "elevenlabs",
        "eleven_v3",
        "matilda",
    )


@pytest.mark.asyncio
async def test_a_named_voice_wins_and_the_rest_comes_from_the_held_choice() -> None:
    spec = await _filled(SynthesisSpec(voice="roger"))

    assert (spec.provider, spec.model, spec.voice) == (
        "elevenlabs",
        "eleven_v3",
        "roger",
    )


@pytest.mark.asyncio
async def test_another_provider_inherits_neither_model_nor_voice() -> None:
    """A held voice belongs to the held provider, so polly speaks its own default."""
    spec = await _filled(SynthesisSpec(provider="polly"))

    assert (spec.provider, spec.model, spec.voice) == ("polly", None, None)


@pytest.mark.asyncio
async def test_a_modelless_held_provider_sends_no_model() -> None:
    held = FixedChoice(VoiceTriple("say", "", "samantha"))

    spec = await SpeechDefaults(held).fill(SynthesisSpec())

    assert (spec.provider, spec.model, spec.voice) == ("say", None, "samantha")


@pytest.mark.asyncio
async def test_the_held_choice_is_read_for_the_requests_repo() -> None:
    held = FixedChoice(_HELD)

    await SpeechDefaults(held).fill(SynthesisSpec(repo="/work/a"))

    assert held.seen == ["/work/a"]


@pytest.mark.asyncio
async def test_nothing_usable_is_a_refusal_naming_why() -> None:
    with pytest.raises(NoVoiceAvailableError, match="no provider is usable"):
        await SpeechDefaults(FixedChoice(None)).fill(SynthesisSpec())


@pytest.mark.asyncio
async def test_a_request_naming_everything_reads_nothing() -> None:
    held = FixedChoice(_HELD)
    named = SynthesisSpec(provider="polly", model="x", voice="joanna")

    assert await SpeechDefaults(held).fill(named) == named
    assert held.seen == []


@pytest.mark.asyncio
async def test_a_provider_named_in_another_case_still_inherits_the_held_model() -> None:
    """``ElevenLabs`` is the held ``elevenlabs``, so its model and voice follow."""
    held = VoiceTriple("elevenlabs", "v3", "roger")
    spec = await SpeechDefaults(FixedChoice(held)).fill(
        SynthesisSpec(provider="ElevenLabs")
    )

    assert (spec.model, spec.voice) == ("v3", "roger")
