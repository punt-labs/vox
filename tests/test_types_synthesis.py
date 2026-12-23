"""Tests for punt_vox.core.types.synthesis -- SynthesisSpec dataclass."""

from __future__ import annotations

import pytest

from punt_vox.core.types.synthesis import DEFAULT_RATE, SynthesisSpec
from punt_vox.core.types.voice_tuning import VoiceTuning


class TestSynthesisSpecValidate:
    """SynthesisSpec.validate rejects out-of-range voice settings."""

    def test_valid_all_none(self) -> None:
        spec = SynthesisSpec()
        spec.validate()  # should not raise

    def test_valid_in_range(self) -> None:
        spec = SynthesisSpec(
            tuning=VoiceTuning(stability=0.5, similarity=0.8, style=0.3)
        )
        spec.validate()

    def test_valid_boundary_zero(self) -> None:
        spec = SynthesisSpec(
            tuning=VoiceTuning(stability=0.0, similarity=0.0, style=0.0)
        )
        spec.validate()

    def test_valid_boundary_one(self) -> None:
        spec = SynthesisSpec(
            tuning=VoiceTuning(stability=1.0, similarity=1.0, style=1.0)
        )
        spec.validate()

    def test_valid_minimum_rate(self) -> None:
        SynthesisSpec(rate=1).validate()

    @pytest.mark.parametrize("rate", [0, -1])
    def test_nonpositive_rate(self, rate: int) -> None:
        with pytest.raises(
            ValueError, match=f"rate must be greater than 0, got {rate}"
        ):
            SynthesisSpec(rate=rate).validate()

    def test_stability_too_high(self) -> None:
        spec = SynthesisSpec(tuning=VoiceTuning(stability=1.5))
        with pytest.raises(ValueError, match="stability"):
            spec.validate()

    def test_stability_negative(self) -> None:
        spec = SynthesisSpec(tuning=VoiceTuning(stability=-0.1))
        with pytest.raises(ValueError, match="stability"):
            spec.validate()

    def test_similarity_too_high(self) -> None:
        spec = SynthesisSpec(tuning=VoiceTuning(similarity=2.0))
        with pytest.raises(ValueError, match="similarity"):
            spec.validate()

    def test_style_too_high(self) -> None:
        spec = SynthesisSpec(tuning=VoiceTuning(style=1.01))
        with pytest.raises(ValueError, match="style"):
            spec.validate()

    def test_error_message_includes_value(self) -> None:
        spec = SynthesisSpec(tuning=VoiceTuning(stability=5.0))
        with pytest.raises(ValueError, match=r"5\.0"):
            spec.validate()


class TestSynthesisSpecToClientKwargs:
    """SynthesisSpec.to_client_kwargs omits None values."""

    def test_empty_spec_carries_default_rate(self) -> None:
        # rate is the one field always present: an unset rate falls back to
        # DEFAULT_RATE so the wire message never omits speed (regression: a
        # missing rate let providers default to 100 instead of 90).
        spec = SynthesisSpec()
        assert spec.to_client_kwargs() == {"rate": DEFAULT_RATE}

    def test_unset_rate_defaults_to_90(self) -> None:
        spec = SynthesisSpec(voice="roger")
        assert spec.to_client_kwargs()["rate"] == 90
        assert DEFAULT_RATE == 90

    def test_explicit_rate_overrides_default(self) -> None:
        spec = SynthesisSpec(rate=120)
        assert spec.to_client_kwargs()["rate"] == 120

    def test_includes_non_none_values(self) -> None:
        spec = SynthesisSpec(voice="matilda", provider="elevenlabs", rate=90)
        kwargs = spec.to_client_kwargs()
        assert kwargs == {"voice": "matilda", "provider": "elevenlabs", "rate": 90}

    def test_omits_none_values(self) -> None:
        spec = SynthesisSpec(voice="roger", tuning=VoiceTuning(similarity=0.7))
        kwargs = spec.to_client_kwargs()
        assert "stability" not in kwargs
        assert kwargs["similarity"] == 0.7
        assert kwargs["voice"] == "roger"

    def test_includes_all_fields_when_set(self) -> None:
        spec = SynthesisSpec(
            voice="matilda",
            language="de",
            rate=90,
            provider="elevenlabs",
            model="eleven_v3",
            tuning=VoiceTuning(
                stability=0.5,
                similarity=0.8,
                style=0.3,
                speaker_boost=True,
            ),
            api_key="sk-test",
            vibe_tags="[warm]",
        )
        kwargs = spec.to_client_kwargs()
        assert len(kwargs) == 11
        assert kwargs["voice"] == "matilda"
        assert kwargs["language"] == "de"
        assert kwargs["rate"] == 90
        assert kwargs["provider"] == "elevenlabs"
        assert kwargs["model"] == "eleven_v3"
        assert kwargs["stability"] == 0.5
        assert kwargs["similarity"] == 0.8
        assert kwargs["style"] == 0.3
        assert kwargs["speaker_boost"] is True
        assert kwargs["api_key"] == "sk-test"
        assert kwargs["vibe_tags"] == "[warm]"

    def test_once_not_included(self) -> None:
        """The ``once`` field is a CLI/handler concern, not a client kwarg."""
        spec = SynthesisSpec(voice="roger", once=True)
        kwargs = spec.to_client_kwargs()
        assert "once" not in kwargs

    def test_speaker_boost_false_included(self) -> None:
        """``speaker_boost=False`` is distinct from None and must be forwarded."""
        spec = SynthesisSpec(tuning=VoiceTuning(speaker_boost=False))
        kwargs = spec.to_client_kwargs()
        assert kwargs["speaker_boost"] is False


class TestSynthesisSpecFrozen:
    """SynthesisSpec is immutable."""

    def test_cannot_assign(self) -> None:
        spec = SynthesisSpec(voice="matilda")
        with pytest.raises(AttributeError):
            spec.voice = "roger"  # type: ignore[misc]

    def test_has_slots(self) -> None:
        spec = SynthesisSpec()
        assert not hasattr(spec, "__dict__")


class TestNormalizeVoice:
    """normalize_voice strips a stray leading '@' sigil, leniently."""

    def test_bare_name_unchanged(self) -> None:
        assert SynthesisSpec.normalize_voice("sarah") == "sarah"

    def test_leading_at_stripped(self) -> None:
        assert SynthesisSpec.normalize_voice("@sarah") == "sarah"

    def test_lone_at_is_none(self) -> None:
        assert SynthesisSpec.normalize_voice("@") is None

    def test_none_is_none(self) -> None:
        assert SynthesisSpec.normalize_voice(None) is None

    def test_blank_is_none(self) -> None:
        assert SynthesisSpec.normalize_voice("   ") is None

    def test_surrounding_whitespace_trimmed(self) -> None:
        assert SynthesisSpec.normalize_voice("  @matilda  ") == "matilda"

    def test_only_one_leading_at_removed(self) -> None:
        # A real voice name never starts with '@'; strip exactly the sigil.
        assert SynthesisSpec.normalize_voice("@@sarah") == "@sarah"


class TestSpecNormalizesVoiceOnConstruction:
    """The voice field is normalized once, at the construction choke point."""

    def test_at_sigil_stripped_on_construction(self) -> None:
        assert SynthesisSpec(voice="@roger").voice == "roger"

    def test_bare_voice_preserved(self) -> None:
        assert SynthesisSpec(voice="roger").voice == "roger"

    def test_lone_at_becomes_none(self) -> None:
        assert SynthesisSpec(voice="@").voice is None

    def test_normalized_voice_reaches_client_kwargs(self) -> None:
        kwargs = SynthesisSpec(voice="@matilda").to_client_kwargs()
        assert kwargs["voice"] == "matilda"


class TestSynthesisSpecRateAdvisory:
    """reply_fields warns only about a rate ElevenLabs did not apply."""

    @pytest.mark.parametrize("model", ["eleven_v3", "eleven_v4", None])
    def test_a_model_without_speed_names_itself(self, model: str | None) -> None:
        spec = SynthesisSpec(provider="elevenlabs", model=model, rate=120)
        shown = model or "eleven_v3"
        assert spec.reply_fields()["warning"] == (
            f"ElevenLabs model {shown} does not apply a speech rate;"
            " the requested 120% was not used."
        )

    def test_a_speed_model_applying_the_rate_has_no_warning(self) -> None:
        spec = SynthesisSpec(
            provider="elevenlabs", model="eleven_multilingual_v2", rate=120
        )
        assert "warning" not in spec.reply_fields()

    def test_a_clamped_rate_reports_what_was_used(self) -> None:
        spec = SynthesisSpec(
            provider="elevenlabs", model="eleven_multilingual_v2", rate=50
        )
        assert spec.reply_fields()["warning"] == (
            "ElevenLabs applies speech rates from 70% to 120%; 50% was used as 70%."
        )

    @pytest.mark.parametrize("rate", [None, DEFAULT_RATE])
    def test_the_default_rate_never_warns(self, rate: int | None) -> None:
        spec = SynthesisSpec(provider="elevenlabs", model="eleven_v3", rate=rate)
        assert "warning" not in spec.reply_fields()


class TestSynthesisSpecAudible:
    """audible() keeps only the rate the provider applies, for cache identity."""

    def test_elevenlabs_without_speed_drops_the_rate(self) -> None:
        spec = SynthesisSpec(provider="elevenlabs", model="eleven_v3", rate=120)
        assert spec.audible() == SynthesisSpec(provider="elevenlabs", model="eleven_v3")

    def test_elevenlabs_with_speed_keeps_the_applied_rate(self) -> None:
        spec = SynthesisSpec(
            provider="elevenlabs", model="eleven_flash_v2_5", rate=50, voice="sarah"
        )
        assert spec.audible() == SynthesisSpec(
            provider="elevenlabs", model="eleven_flash_v2_5", rate=70, voice="sarah"
        )

    @pytest.mark.parametrize("provider", ["openai", "polly", "say", "espeak", None])
    def test_another_provider_keeps_its_rate(self, provider: str | None) -> None:
        spec = SynthesisSpec(provider=provider, rate=120)
        assert spec.audible() == spec
