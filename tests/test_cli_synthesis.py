"""Tests for the shared CLI synthesis boundary."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
import typer

from punt_vox.cli.output_formatter import OutputFormatter
from punt_vox.cli.synthesis import CliSynthesis
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_tuning import VoiceTuning

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("content", "error"),
    [
        ("[", "invalid JSON"),
        ('["Hello"]', "stability must be between 0.0 and 1.0"),
    ],
)
def test_prepare_resolves_input_before_validating_options(
    tmp_path: Path, content: str, error: str
) -> None:
    source = tmp_path / "segments.json"
    source.write_text(content, encoding="utf-8")
    synthesis = CliSynthesis(OutputFormatter())

    with pytest.raises(typer.BadParameter, match=error):
        synthesis.prepare(
            None,
            source,
            SynthesisSpec(
                voice=None,
                language=None,
                rate=90,
                provider=None,
                model=None,
                tuning=VoiceTuning(
                    stability=2.0,
                    similarity=None,
                    style=None,
                    speaker_boost=None,
                ),
            ),
        )


def test_prepare_carries_every_setting_and_the_per_call_key() -> None:
    settings = SynthesisSpec(
        voice="@sarah",
        language="de",
        rate=110,
        provider="elevenlabs",
        model="eleven_v3",
        tuning=VoiceTuning(stability=0.4, speaker_boost=True),
    )
    segments, spec = CliSynthesis(OutputFormatter()).prepare(
        "hello", None, settings, "sk_test"
    )
    assert segments == ["hello"]
    assert (spec.voice, spec.language, spec.rate) == ("sarah", "de", 110)
    assert (spec.provider, spec.model) == ("elevenlabs", "eleven_v3")
    assert spec.api_key == "sk_test"
    assert spec.tuning.speaker_boost is True
