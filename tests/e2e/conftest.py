"""A private daemon whose ElevenLabs is a stand-in."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from .fake_elevenlabs import TONE_PITCHES, TONE_SECONDS, FakeElevenLabs
from .private_vox import PrivateVox, write_tone
from .test_installed_mcp import _installed_binary


@pytest.fixture
def elevenlabs(tmp_path: Path) -> Iterator[FakeElevenLabs]:
    """Run a stand-in for ElevenLabs that answers with short tones."""
    tones = [tmp_path / f"{pitch}.mp3" for pitch in TONE_PITCHES]
    for tone, pitch in zip(tones, TONE_PITCHES, strict=True):
        write_tone(tone, pitch, TONE_SECONDS)
    with FakeElevenLabs(tuple(tone.read_bytes() for tone in tones), tmp_path) as fake:
        yield fake


@pytest.fixture
def vox(elevenlabs: FakeElevenLabs) -> Iterator[PrivateVox]:
    """Run a daemon whose ElevenLabs requests all go to the stand-in."""
    with PrivateVox.temporary(_installed_binary(), elevenlabs.env) as private:
        private.start()
        yield private
