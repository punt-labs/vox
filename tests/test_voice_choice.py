"""A VoiceChoice cannot be built from a triple the catalogue cannot back."""

from __future__ import annotations

import pytest
from _voice_catalogue import FakeCatalogue

from punt_vox.core.voice_choice import UnbackedChoiceError, VoiceChoice


def test_choice_model_belongs_to_provider() -> None:
    with pytest.raises(UnbackedChoiceError, match="does not belong to provider"):
        VoiceChoice(FakeCatalogue(), "elevenlabs", "tts1", "matilda")


def test_choice_model_of_modelless_provider_is_empty() -> None:
    assert VoiceChoice(FakeCatalogue(), "polly", "", "joanna").model == ""
    with pytest.raises(UnbackedChoiceError, match="does not belong to provider"):
        VoiceChoice(FakeCatalogue(), "polly", "v3", "joanna")


def test_choice_voice_belongs_to_roster() -> None:
    with pytest.raises(UnbackedChoiceError, match="not in the roster"):
        VoiceChoice(FakeCatalogue(), "elevenlabs", "v3", "nova")


def test_choice_rejects_unusable_provider() -> None:
    """openai's first model has an empty roster, so no triple can start there."""
    with pytest.raises(UnbackedChoiceError, match="no voices for its first model"):
        VoiceChoice(FakeCatalogue(), "openai", "tts1hd", "nova")


def test_choice_rejects_unknown_provider() -> None:
    with pytest.raises(UnbackedChoiceError, match="unknown provider"):
        VoiceChoice(FakeCatalogue(), "nowhere", "", "x")


def test_choice_is_never_partial() -> None:
    choice = VoiceChoice(FakeCatalogue(), "elevenlabs", "v3", "roger")
    triple = choice.triple()
    assert (triple.provider, triple.model, triple.voice) == (
        "elevenlabs",
        "v3",
        "roger",
    )


def test_choices_with_equal_triples_are_equal() -> None:
    catalogue = FakeCatalogue()
    built = VoiceChoice(catalogue, "polly", "", "joanna")
    rebuilt = VoiceChoice(
        catalogue,
        built.triple().provider,
        built.triple().model,
        built.triple().voice,
    )

    assert built == rebuilt


def test_choices_with_different_voices_differ() -> None:
    catalogue = FakeCatalogue()

    assert VoiceChoice(catalogue, "elevenlabs", "v3", "matilda") != VoiceChoice(
        catalogue, "elevenlabs", "v3", "roger"
    )


def test_choice_roster_fault_is_not_an_unbacked_triple() -> None:
    """A provider that fails to answer is not a verdict on the triple."""
    catalogue = FakeCatalogue()
    catalogue.fail_roster("elevenlabs", "v3", ValueError("provider is down"))

    with pytest.raises(ValueError, match="provider is down") as caught:
        VoiceChoice(catalogue, "elevenlabs", "v3", "matilda")

    assert not isinstance(caught.value, UnbackedChoiceError)
