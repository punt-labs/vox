"""Tests for the provider/model roster target and wire request."""

from __future__ import annotations

import pytest

from punt_vox.core.voice_target import VoiceTarget


@pytest.mark.parametrize(
    ("target", "fields"),
    [
        (VoiceTarget("openai"), {}),
        (VoiceTarget("openai", "  "), {}),
        (VoiceTarget("openai", " gpt-4o-mini-tts "), {"model": "gpt-4o-mini-tts"}),
    ],
)
def test_request_includes_only_a_nonblank_model(
    target: VoiceTarget, fields: dict[str, str]
) -> None:
    assert target.request() == {
        "type": "voices",
        "provider": "openai",
        **fields,
    }
