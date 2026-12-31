"""Making a track with the installed command, from the script to the tagged file."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import httpx
import pytest
from mutagen.id3 import ID3
from mutagen.mp3 import MP3

from .fake_elevenlabs import FakeElevenLabs
from .private_vox import PrivateVox, write_tone
from .test_installed_mcp import _installed_binary

pytestmark = pytest.mark.e2e

_SECONDS = 3.0
_PROMPT = "Slow warm pads over a soft low drone, no drums"
_TITLE = "Slow Warm Pads"  # the name vox makes from the start of the prompt
_SCRIPT = {"base_prompt": _PROMPT, "style": "ambient", "vibe": "calm"}
_FRAMES = ("TALB", "TIT2", "TCON", "TRCK", "TXXX:vox prompt")


@pytest.fixture
def elevenlabs(tmp_path: Path) -> Iterator[FakeElevenLabs]:
    """Run a stand-in for ElevenLabs that answers with a short tone."""
    tone = tmp_path / "tone.mp3"
    write_tone(tone, 330, _SECONDS)
    with FakeElevenLabs(tone.read_bytes(), tmp_path) as fake:
        yield fake


@pytest.fixture
def vox(elevenlabs: FakeElevenLabs) -> Iterator[PrivateVox]:
    """Run a daemon whose ElevenLabs requests all go to the stand-in."""
    with PrivateVox.temporary(_installed_binary(), elevenlabs.env) as private:
        private.start()
        yield private


def _finished(vox: PrivateVox, album: str) -> dict[str, object]:
    """Return what ``vox music show`` says once the album is no longer being made."""

    def making() -> object:
        program = cast("dict[str, object]", vox.music("show", album)["program"])
        return program["making"]

    vox.wait_for(lambda: making() is False, "the track to be made")
    return vox.music("show", album)


def _texts(tags: ID3, frame: str) -> list[str]:
    """Return the text of each ``frame`` in ``tags``."""
    return [str(found) for found in tags.getall(frame)]


def test_a_new_track_is_tagged_and_its_length_recorded(
    vox: PrivateVox, elevenlabs: FakeElevenLabs
) -> None:
    made = vox.music("create", stdin=json.dumps(_SCRIPT))
    assert (made["applied"], made["started"]) == (True, [1])
    album = str(made["album"])

    shown = _finished(vox, album)

    assert elevenlabs.refused == []
    assert [asked["prompt"] for asked in elevenlabs.music_requests] == [_PROMPT]
    parts = cast("list[dict[str, object]]", shown["parts"])
    assert [(part["part"], part["title"]) for part in parts] == [(1, _TITLE)], shown
    # An MP3 holds whole frames of 26 ms, and the encoder may pad by one or two.
    assert parts[0]["duration_ms"] == pytest.approx(_SECONDS * 1000, abs=60)

    (saved,) = (vox.home / "Music" / "vox").rglob("*.mp3")
    tags = ID3(saved)
    assert {frame: _texts(tags, frame) for frame in _FRAMES} == {
        "TALB": [album],
        "TIT2": [_TITLE],
        "TCON": ["ambient"],
        "TRCK": ["1/1"],
        "TXXX:vox prompt": [_PROMPT],
    }
    assert MP3(saved).info.length == pytest.approx(_SECONDS, abs=0.06)


def test_the_stand_in_refuses_every_other_host(elevenlabs: FakeElevenLabs) -> None:
    with (
        httpx.Client(proxy=elevenlabs.env["HTTPS_PROXY"], trust_env=False) as client,
        pytest.raises(httpx.ProxyError, match="403"),
    ):
        client.get("https://other-host.invalid/v1/music/stream")

    assert elevenlabs.refused == ["CONNECT other-host.invalid:443: 403"]
    assert elevenlabs.music_requests == []
