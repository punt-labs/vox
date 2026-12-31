"""Tests for SynthesisBackend: the concrete pieces a synthesis runs through."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from punt_vox.core.types.provider_protocols import SynthesisSpec
from punt_vox.daemon.synthesis_backend import SynthesisBackend
from punt_vox.daemon.synthesis_cache import SynthesisCache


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
