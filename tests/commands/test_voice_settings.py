"""The voice listing's settings contract is satisfied by the resolved config."""

from __future__ import annotations

from punt_vox.cli.commands.voice_settings import VoiceSettings
from punt_vox.core.types.vox_config import VoxConfig


def _config() -> VoxConfig:
    return VoxConfig(
        notify="n",
        speak="y",
        vibe_mode="auto",
        voice="adam",
        provider="elevenlabs",
        model="eleven_v3",
        vibe=None,
        vibe_tags=None,
    )


def test_the_resolved_config_satisfies_the_voice_settings_contract() -> None:
    assert isinstance(_config(), VoiceSettings)


def test_the_contract_reads_the_provider_model_and_voice() -> None:
    settings: VoiceSettings = _config()

    assert (settings.provider, settings.model, settings.voice) == (
        "elevenlabs",
        "eleven_v3",
        "adam",
    )


def test_a_value_missing_a_field_does_not_satisfy_the_contract() -> None:
    class _NoVoice:
        provider = "elevenlabs"
        model = "eleven_v3"

    assert not isinstance(_NoVoice(), VoiceSettings)
