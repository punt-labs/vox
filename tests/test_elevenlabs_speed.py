"""Tests for punt_vox.core.types.elevenlabs_speed."""

from __future__ import annotations

import pytest

from punt_vox.core.types.elevenlabs_speed import ElevenLabsSpeed

SPEED_MODELS = [
    "eleven_multilingual_v2",
    "eleven_flash_v2_5",
    "eleven_turbo_v2_5",
    "eleven_turbo_v2",
    "eleven_monolingual_v1",
]


class TestModelSupport:
    @pytest.mark.parametrize("model", SPEED_MODELS)
    def test_these_models_apply_the_requested_rate(self, model: str) -> None:
        speed = ElevenLabsSpeed(model, 120)
        assert speed.supported
        assert speed.applied_rate == 120
        assert speed.speed == pytest.approx(1.2)

    @pytest.mark.parametrize("model", ["eleven_v3", "eleven_v4", "unknown", None])
    def test_other_models_apply_no_rate(self, model: str | None) -> None:
        speed = ElevenLabsSpeed(model, 120)
        assert not speed.supported
        assert speed.applied_rate is None
        assert speed.speed is None


class TestRateConversion:
    @pytest.mark.parametrize(
        ("rate", "speed"), [(70, 0.7), (90, 0.9), (110, 1.1), (120, 1.2)]
    )
    def test_percent_becomes_a_speed_multiplier(self, rate: int, speed: float) -> None:
        assert ElevenLabsSpeed("eleven_flash_v2_5", rate).speed == pytest.approx(speed)

    @pytest.mark.parametrize(("rate", "applied"), [(50, 70), (69, 70), (121, 120)])
    def test_rates_outside_the_provider_range_are_clamped(
        self, rate: int, applied: int
    ) -> None:
        speed = ElevenLabsSpeed("eleven_flash_v2_5", rate)
        assert speed.applied_rate == applied
        assert speed.clamped

    def test_rates_inside_the_range_are_not_clamped(self) -> None:
        assert not ElevenLabsSpeed("eleven_flash_v2_5", 90).clamped

    def test_normal_speed_is_the_voices_own(self) -> None:
        # 100% is speed 1.0, which ElevenLabs documents as "not adjusted".
        speed = ElevenLabsSpeed("eleven_flash_v2_5", 100)
        assert speed.applied_rate is None
        assert speed.speed is None

    def test_no_requested_rate_leaves_the_voice_alone(self) -> None:
        speed = ElevenLabsSpeed("eleven_flash_v2_5", None)
        assert speed.applied_rate is None
        assert speed.speed is None


class TestShortfall:
    def test_an_unsupported_model_says_so(self) -> None:
        assert ElevenLabsSpeed("eleven_v3", 120).shortfall() == (
            "ElevenLabs model eleven_v3 does not apply a speech rate;"
            " the requested 120% was not used."
        )

    def test_a_clamped_rate_says_what_was_used(self) -> None:
        assert ElevenLabsSpeed("eleven_flash_v2_5", 50).shortfall() == (
            "ElevenLabs applies speech rates from 70% to 120%; 50% was used as 70%."
        )

    def test_an_honored_rate_has_no_shortfall(self) -> None:
        assert ElevenLabsSpeed("eleven_flash_v2_5", 120).shortfall() is None

    def test_no_model_names_the_provider_default(self) -> None:
        assert ElevenLabsSpeed(None, 120).shortfall() == (
            "ElevenLabs model eleven_v3 does not apply a speech rate;"
            " the requested 120% was not used."
        )
