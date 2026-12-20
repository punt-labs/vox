"""Tests for punt_vox.core.types.expressive_tags: which models read bracket tags."""

from __future__ import annotations

import pytest

from punt_vox.core.types.expressive_tags import ExpressiveTags


def test_eleven_v3_reads_bracket_tags() -> None:
    assert ExpressiveTags("elevenlabs", "eleven_v3").supported() is True


def test_the_elevenlabs_default_model_reads_bracket_tags() -> None:
    tags = ExpressiveTags("elevenlabs", None)
    assert tags.model == ExpressiveTags.ELEVENLABS_DEFAULT_MODEL == "eleven_v3"
    assert tags.supported() is True


@pytest.mark.parametrize(
    "model", ["eleven_flash_v2_5", "eleven_turbo_v2_5", "eleven_multilingual_v2"]
)
def test_other_elevenlabs_models_strip_bracket_tags(model: str) -> None:
    assert ExpressiveTags("elevenlabs", model).supported() is False


@pytest.mark.parametrize("provider", ["openai", "polly", "say", "espeak", "future"])
def test_other_providers_never_read_bracket_tags(provider: str) -> None:
    assert ExpressiveTags(provider, None).supported() is False
    assert ExpressiveTags(provider, None).model == ""
    assert ExpressiveTags(provider, "eleven_v3").supported() is False


def test_repr_names_the_pair() -> None:
    assert (
        repr(ExpressiveTags("openai", "tts-1")) == "ExpressiveTags('openai', 'tts-1')"
    )
