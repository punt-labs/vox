"""Making speech with the installed command, from the text to the saved file."""

from __future__ import annotations

import subprocess
from array import array
from itertools import batched, pairwise
from pathlib import Path

import pytest

from .fake_elevenlabs import TONE_PITCHES, TONE_SECONDS, FakeElevenLabs
from .private_vox import PrivateVox

pytestmark = pytest.mark.e2e

_RATE = 44_100
_WINDOW_MS = 10
_TONE_MS = round(TONE_SECONDS * 1000)
_PADDING_MS = 150
# An MP3 holds whole frames of 26 ms. This is well under one padding.
_TOLERANCE_MS = 30
_LIMIT = 5_000  # the most characters that eleven_v3 takes in one request


def _saved_speech(vox: PrivateVox, elevenlabs: FakeElevenLabs, text: str) -> array[int]:
    """Record ``text``, and return the samples of the saved file."""

    def rec(*words: str) -> str:
        done = vox.command("rec", *words)
        assert done.returncode == 0, (
            f"{done.stderr}refused: {elevenlabs.refused}\n{vox.log_tail()}"
        )
        return done.stdout.strip()

    name = rec("new", text, "--provider", "elevenlabs", "--model", "eleven_v3")
    rec("get", name)
    return _samples(vox.home / name)


def _samples(mp3: Path) -> array[int]:
    done = subprocess.run(
        [
            *("ffmpeg", "-loglevel", "error", "-i", str(mp3)),
            *("-f", "s16le", "-ac", "1", "-ar", str(_RATE), "-"),
        ],
        capture_output=True,
        check=False,
    )
    # ffmpeg can report damaged audio and still exit with 0.
    said = done.stderr.decode()
    assert (done.returncode, said) == (0, ""), said
    return array("h", done.stdout)


def _assert_tones_then_silence(samples: array[int], pitches: tuple[int, ...]) -> None:
    """Check that the file is the tones in order with no gap, then one padding."""
    windows = batched(samples, _RATE * _WINDOW_MS // 1000, strict=False)
    loudness = [max(map(abs, window)) for window in windows]
    sound_ms = len(pitches) * _TONE_MS
    length = len(loudness) * _WINDOW_MS
    assert length == pytest.approx(sound_ms + _PADDING_MS, abs=_TOLERANCE_MS)
    sound = loudness[: (sound_ms - _TOLERANCE_MS) // _WINDOW_MS]
    silence = loudness[(sound_ms + _TOLERANCE_MS) // _WINDOW_MS :]
    assert min(sound) > 2000, f"quiet at {sound.index(min(sound)) * _WINDOW_MS} ms"
    assert max(silence) < 20
    heard = [_pitch(samples, number) for number in range(len(pitches))]
    assert heard == pytest.approx(pitches, abs=5)


def _pitch(samples: array[int], number: int) -> int:
    """Return the pitch in Hz of the second in the middle of tone ``number``."""
    start = round((number * TONE_SECONDS + TONE_SECONDS / 2 - 0.5) * _RATE)
    second = samples[start : start + _RATE]
    return sum(before < 0 <= after for before, after in pairwise(second))


def _texts(elevenlabs: FakeElevenLabs) -> list[str]:
    return [str(asked["text"]) for asked in elevenlabs.speech_requests]


def test_short_text_is_one_request_and_ends_in_silence(
    vox: PrivateVox, elevenlabs: FakeElevenLabs
) -> None:
    text = "The boat waits by the river."

    samples = _saved_speech(vox, elevenlabs, text)

    assert (elevenlabs.refused, _texts(elevenlabs)) == ([], [text])
    _assert_tones_then_silence(samples, TONE_PITCHES[:1])


def test_text_over_the_limit_is_joined_in_order_without_a_pause(
    vox: PrivateVox, elevenlabs: FakeElevenLabs
) -> None:
    text = " ".join(f"The boat waits by the river on day {n}." for n in range(300))

    samples = _saved_speech(vox, elevenlabs, text)

    texts = _texts(elevenlabs)
    assert (elevenlabs.refused, " ".join(texts)) == ([], text)
    assert len(texts) == len(TONE_PITCHES), [len(part) for part in texts]
    assert max(map(len, texts)) <= _LIMIT
    _assert_tones_then_silence(samples, TONE_PITCHES)
