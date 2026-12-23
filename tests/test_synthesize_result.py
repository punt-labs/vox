"""SynthesizeResult carries what the daemon spoke with."""

from __future__ import annotations

from punt_vox.client.results import SynthesizeResult


def test_a_spoken_reply_carries_provider_model_and_voice() -> None:
    result = SynthesizeResult.from_terminal(
        "r1",
        {"type": "done", "provider": "polly", "model": "neural", "voice": "joanna"},
    )

    assert (result.provider, result.model, result.voice) == (
        "polly",
        "neural",
        "joanna",
    )


def test_a_deduped_reply_carries_what_spoke_the_first_time() -> None:
    result = SynthesizeResult.from_terminal(
        "r1", {"type": "done", "deduped": True, "provider": "say", "voice": "samantha"}
    )

    assert (result.deduped, result.provider, result.voice) == (True, "say", "samantha")


def test_a_reply_naming_none_leaves_them_unset() -> None:
    result = SynthesizeResult.from_terminal("r1", {"type": "done"})

    assert (result.provider, result.model, result.voice) == (None, None, None)


def test_a_dropped_reply_names_nothing_spoke() -> None:
    result = SynthesizeResult.from_terminal(
        "r1", {"type": "done", "dropped": "voice_call", "provider": "say"}
    )

    assert result.provider is None
