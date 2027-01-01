"""Tests for SynthesisBackend: the concrete pieces a synthesis runs through."""

from __future__ import annotations

import os
import tempfile
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import ANY, MagicMock, patch

import pytest
from pydub import AudioSegment
from pydub.exceptions import CouldntDecodeError

from punt_vox.core.types.provider_protocols import AudioRequest, SynthesisSpec
from punt_vox.daemon.output_discard import OutputDiscard
from punt_vox.daemon.providers.polly import PollyProvider
from punt_vox.daemon.synthesis_backend import SynthesisBackend
from punt_vox.daemon.synthesis_cache import SynthesisCache
from punt_vox.daemon.temp_synthesis import synthesize_to_temp


def test_provider_returns_the_named_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both the availability check and the provider look for eSpeak on PATH.
    (tmp_path / "espeak-ng").touch(mode=0o700)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)

    provider = SynthesisBackend.provider("espeak", None)

    assert provider.name == "espeak"


def test_provider_refuses_an_unknown_name() -> None:
    with pytest.raises(ValueError, match="no-such-provider"):
        SynthesisBackend.provider("no-such-provider", None)


def test_synthesize_returns_the_provider_s_result_and_pads_its_audio(
    polly_provider: PollyProvider, tmp_path: Path
) -> None:
    request = AudioRequest(text="안녕하세요", voice="seoyeon", rate=75)
    unpadded = polly_provider.synthesize(request, tmp_path / "unpadded.mp3")
    out = tmp_path / "speech.mp3"

    with patch.object(
        AudioSegment, "export", autospec=True, side_effect=AudioSegment.export
    ) as export:
        result = SynthesisBackend.synthesize(polly_provider, request, out)

    assert result == replace(unpadded, path=out)
    export.assert_called_once_with(ANY, str(out), format="mp3")
    pcm = export.call_args.args[0]
    source = AudioSegment.from_mp3(unpadded.path)
    assert len(pcm) - len(source) == 150
    assert pcm[-150:].max == 0

    # A second MP3 round trip can add decoder delay. Compare like encodings.
    control = tmp_path / "control.mp3"
    expected = source + AudioSegment.silent(duration=150, frame_rate=source.frame_rate)
    expected.export(str(control), format="mp3")
    assert len(AudioSegment.from_mp3(out)) == len(AudioSegment.from_mp3(control))


async def test_audio_that_cannot_be_decoded_raises_and_leaves_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def write_noise(_request: AudioRequest, path: Path) -> None:
        path.write_bytes(b"no mp3")

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    provider = MagicMock(spec=PollyProvider)
    provider.synthesize.side_effect = write_noise
    speak = partial(SynthesisBackend.synthesize, provider)

    with pytest.raises(CouldntDecodeError):
        await synthesize_to_temp(speak, AudioRequest(text="hello"), 5, OutputDiscard)

    provider.synthesize.assert_called_once()
    assert list(tmp_path.iterdir()) == []


def test_key_scope_without_a_caller_key_leaves_the_environment_alone() -> None:
    scope = SynthesisBackend.key_scope("elevenlabs", None)

    assert scope.injects is False


def test_key_scope_holds_a_caller_key_only_inside_the_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ELEVENLABS_API_KEY", "daemon-key")
    scope = SynthesisBackend.key_scope("elevenlabs", "caller-key")

    with scope.applied():
        assert os.environ["ELEVENLABS_API_KEY"] == "caller-key"

    assert scope.injects is True
    assert os.environ["ELEVENLABS_API_KEY"] == "daemon-key"


async def test_cache_never_serves_a_request_that_carries_its_own_key() -> None:
    spec = SynthesisSpec(provider="elevenlabs", api_key="caller-key")

    entry = SynthesisBackend.cache("hello", spec, 5, None)

    assert isinstance(entry, SynthesisCache)
    assert await entry.outcome() is None


def test_direct_result_passes_the_exit_code_through() -> None:
    with SynthesisBackend.span("espeak", "hi", cached=False):
        assert SynthesisBackend.direct_result(0) == 0
        assert SynthesisBackend.direct_result(None) is None
