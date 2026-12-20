"""Tests for :mod:`punt_vox.daemon.voice_call.mic_input`."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.daemon.conversation_mode.audio_chunk import AudioChunk
from punt_vox.daemon.voice_call.mic_input import MicInput

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from punt_vox.daemon.conversation_mode.mic_audio_source import MicAudioSource


class _FakeMicSource:
    """A MicAudioSource double whose capture yields a fixed run of 20 ms chunks."""

    closed: bool

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.closed = False

    def open(self) -> _FakeMicSource:
        return self

    async def chunks(self) -> AsyncGenerator[AudioChunk]:
        for pcm in self._chunks:
            yield AudioChunk(pcm=pcm, duration_s=0.02)

    def close(self) -> None:
        self.closed = True


def _source(chunks: list[bytes]) -> MicAudioSource:
    return cast("MicAudioSource", _FakeMicSource(chunks))


@pytest.mark.parametrize("echo_control", ["headset", "aec"])
async def test_from_wire_accepts_a_declared_echo_protection(echo_control: str) -> None:
    mic = MicInput.from_wire({"echo_control": echo_control}, _source([b"a\x00"]))
    mic.open()
    assert [pcm async for pcm in mic.chunks()] == [b"a\x00"]


@pytest.mark.parametrize(
    "msg", [{}, {"echo_control": True}, {"echo_control": "speakers"}]
)
def test_from_wire_refuses_a_request_without_echo_protection(
    msg: dict[str, object],
) -> None:
    with pytest.raises(ValueError, match="Live calls require echo protection") as f:
        MicInput.from_wire(msg, _source([]))
    assert "vox call --headset" in str(f.value)
    assert "vox call --aec" in str(f.value)


@pytest.mark.parametrize("value", ["headset", "aec"])
def test_echo_label_keeps_an_accepted_declaration(value: str) -> None:
    assert MicInput.echo_label(value) == value


def test_echo_label_names_an_absent_declaration_none() -> None:
    assert MicInput.echo_label(None) == "none"


@pytest.mark.parametrize("value", ["speakers", "head\nset", "none", True, 3])
def test_echo_label_replaces_anything_else(value: object) -> None:
    assert MicInput.echo_label(value) == "other"


def test_chunks_before_open_is_refused() -> None:
    with pytest.raises(ValueError, match="not open"):
        MicInput(_source([]), "headset").chunks()


def test_close_before_open_releases_nothing() -> None:
    source = _FakeMicSource([])
    mic = MicInput(cast("MicAudioSource", source), "headset")
    mic.close()
    assert not source.closed


def test_close_releases_the_capture_and_is_safe_twice() -> None:
    source = _FakeMicSource([])
    mic = MicInput(cast("MicAudioSource", source), "headset")
    mic.open()
    mic.close()
    mic.close()
    assert source.closed


_LOUD = (8000).to_bytes(2, "little", signed=True) * 320  # 20 ms at 16 kHz


@pytest.mark.parametrize(("echo_control", "contradicted"), [("headset", 1), ("aec", 0)])
async def test_a_loud_capture_contradicts_a_declared_headset_only(
    echo_control: str, contradicted: int, caplog: pytest.LogCaptureFixture
) -> None:
    mic = MicInput.from_wire({"echo_control": echo_control}, _source([_LOUD] * 50))
    mic.open()
    with caplog.at_level(logging.WARNING):
        [pcm async for pcm in mic.chunks()]
    declared = [r for r in caplog.records if "declared a headset" in r.message]
    assert len(declared) == contradicted
