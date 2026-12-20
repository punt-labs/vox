"""Tests for :mod:`punt_vox.daemon.voice_call.caller_voice`."""

from __future__ import annotations

from array import array

from punt_vox.daemon.voice_call.caller_voice import CallerVoice

_LOUD = array("h", [8000] * 320).tobytes()
_QUIET = array("h", [100] * 320).tobytes()


def _chunks(voice: CallerVoice, chunk: bytes, count: int, *, muted: bool) -> list[bool]:
    return [bool(voice.talks_over(chunk, muted=muted)) for _ in range(count)]


def test_ten_loud_chunks_in_a_row_are_a_person_talking() -> None:
    results = _chunks(CallerVoice(), _LOUD, 10, muted=True)
    assert results == [False] * 9 + [True]


def test_a_quiet_chunk_ends_the_run() -> None:
    voice = CallerVoice()
    _chunks(voice, _LOUD, 9, muted=True)
    assert not voice.talks_over(_QUIET, muted=True)
    assert _chunks(voice, _LOUD, 9, muted=True) == [False] * 9


def test_nobody_talks_over_a_mute_that_is_not_in_force() -> None:
    assert _chunks(CallerVoice(), _LOUD, 20, muted=False) == [False] * 20


def test_a_completed_run_is_spent() -> None:
    voice = CallerVoice()
    assert _chunks(voice, _LOUD, 10, muted=True)[-1]
    assert not voice.talks_over(_LOUD, muted=True)


def test_an_empty_chunk_is_silence() -> None:
    assert not CallerVoice().talks_over(b"", muted=True)
