"""Tests for the shared CLI synthesis boundary."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
import typer

from punt_vox.cli.synthesis import CliSynthesis
from punt_vox.core.output_formatter import OutputFormatter
from punt_vox.core.types.cli_synthesis import VoiceSettings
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
            VoiceSettings(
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
