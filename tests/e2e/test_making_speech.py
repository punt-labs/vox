"""Making speech with the installed command, from the text to the saved file."""

from __future__ import annotations

import subprocess
from array import array
from itertools import batched
from pathlib import Path

import pytest

from .fake_elevenlabs import TONE_SECONDS, FakeElevenLabs
from .private_vox import PrivateVox

pytestmark = pytest.mark.e2e

_RATE = 44_100
_WINDOW_MS = 10
_TONE_MS = round(TONE_SECONDS * 1000)
_PADDING_MS = 150
# An MP3 holds whole frames of 26 ms. This is well under one padding.
_TOLERANCE_MS = 30
_LIMIT = 5_000  # the most characters that eleven_v3 takes in one request


def _saved_speech(vox: PrivateVox, text: str) -> list[int]:
    """Record ``text``, and return the loudest sample of each 10 ms of the file."""
    made = vox.command(
        "rec", "new", text, "--provider", "elevenlabs", "--model", "eleven_v3"
    )
    assert made.returncode == 0, made.stderr
    got = vox.command("rec", "get", made.stdout.strip())
    assert got.returncode == 0, got.stderr
    return _loudness(vox.home / made.stdout.strip())


def _loudness(mp3: Path) -> list[int]:
    raw = subprocess.run(
        [
            *("ffmpeg", "-loglevel", "error", "-i", str(mp3)),
            *("-f", "s16le", "-ac", "1", "-ar", str(_RATE), "-"),
        ],
        capture_output=True,
        check=True,
    ).stdout
    samples = array("h", raw)
    windows = batched(samples, _RATE * _WINDOW_MS // 1000, strict=False)
    return [max(map(abs, window)) for window in windows]


def _assert_sound_then_silence(
    loudness: list[int], sound_ms: int, silence_ms: int
) -> None:
    """Check that the file is ``sound_ms`` with no gap, then ``silence_ms``."""
    length = len(loudness) * _WINDOW_MS
    assert length == pytest.approx(sound_ms + silence_ms, abs=_TOLERANCE_MS)
    sound = loudness[: (sound_ms - _TOLERANCE_MS) // _WINDOW_MS]
    silence = loudness[(sound_ms + _TOLERANCE_MS) // _WINDOW_MS :]
    assert min(sound) > 2000, f"quiet at {sound.index(min(sound)) * _WINDOW_MS} ms"
    assert max(silence) < 20


def _texts(elevenlabs: FakeElevenLabs) -> list[str]:
    return [str(asked["text"]) for asked in elevenlabs.speech_requests]


def test_short_text_is_one_request_and_ends_in_silence(
    vox: PrivateVox, elevenlabs: FakeElevenLabs
) -> None:
    text = "The boat waits by the river."

    loudness = _saved_speech(vox, text)

    assert (elevenlabs.refused, _texts(elevenlabs)) == ([], [text])
    _assert_sound_then_silence(loudness, _TONE_MS, _PADDING_MS)


def test_text_over_the_limit_is_joined_without_a_pause(
    vox: PrivateVox, elevenlabs: FakeElevenLabs
) -> None:
    text = " ".join(f"The boat waits by the river on day {n}." for n in range(300))

    loudness = _saved_speech(vox, text)

    texts = _texts(elevenlabs)
    assert (elevenlabs.refused, " ".join(texts)) == ([], text)
    assert len(texts) == 3, [len(part) for part in texts]
    assert max(map(len, texts)) <= _LIMIT
    # Joining the parts pads the end, and saving the speech pads it again.
    _assert_sound_then_silence(loudness, len(texts) * _TONE_MS, 2 * _PADDING_MS)
