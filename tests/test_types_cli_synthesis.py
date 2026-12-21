"""Tests for the voice settings the speech and recording verbs share."""

from __future__ import annotations

import subprocess
import sys

from punt_vox.core.types.cli_synthesis import VoiceSettings
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_tuning import VoiceTuning


def _settings(*, speaker_boost: bool | None) -> VoiceSettings:
    return VoiceSettings(
        voice="@sarah",
        language="de",
        rate=110,
        provider="elevenlabs",
        model="eleven_v3",
        tuning=VoiceTuning(
            stability=0.4,
            similarity=0.6,
            style=0.2,
            speaker_boost=speaker_boost,
        ),
    )


def test_voice_settings_import_without_typer() -> None:
    code = (
        "import sys; import punt_vox.core.types.cli_synthesis; "
        "assert 'typer' not in sys.modules"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    assert result.returncode == 0, result.stderr


def test_the_spec_carries_every_setting_and_the_key() -> None:
    assert _settings(speaker_boost=True).spec("sk_test") == SynthesisSpec(
        voice="sarah",
        language="de",
        rate=110,
        provider="elevenlabs",
        model="eleven_v3",
        tuning=VoiceTuning(
            stability=0.4,
            similarity=0.6,
            style=0.2,
            speaker_boost=True,
        ),
        api_key="sk_test",
    )


def test_an_unset_speaker_boost_stays_absent() -> None:
    spec = _settings(speaker_boost=None).spec(None)
    assert spec.tuning.speaker_boost is None
    assert spec.api_key is None
