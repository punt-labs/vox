"""A private daemon whose ElevenLabs is a stand-in."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from .fake_elevenlabs import TONE_SECONDS, FakeElevenLabs
from .private_vox import PrivateVox, write_tone
from .test_installed_mcp import _installed_binary


@pytest.fixture
def elevenlabs(tmp_path: Path) -> Iterator[FakeElevenLabs]:
    """Run a stand-in for ElevenLabs that answers with a short tone."""
    tone = tmp_path / "tone.mp3"
    write_tone(tone, 330, TONE_SECONDS)
    with FakeElevenLabs(tone.read_bytes(), tmp_path) as fake:
        yield fake


@pytest.fixture
def vox(elevenlabs: FakeElevenLabs) -> Iterator[PrivateVox]:
    """Run a daemon whose ElevenLabs requests all go to the stand-in."""
    with PrivateVox.temporary(_installed_binary(), elevenlabs.env) as private:
        private.start()
        yield private
