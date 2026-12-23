"""A hook leaves a trace when a voice call kept its speech or chime from playing."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

from punt_vox.client.play_result import PlayResult
from punt_vox.client.results import SynthesizeResult
from punt_vox.core.client_errors import VoxdConnectionError, VoxdRejectionError
from punt_vox.core.dirs import find_repo_root
from punt_vox.core.types.vox_config import VoxConfig
from punt_vox.plugins.claude_code.hook_speech import HookSpeech

if TYPE_CHECKING:
    import pytest

_LOGGER = logging.getLogger("test_hook_speech")


def _config() -> VoxConfig:
    return VoxConfig(
        notify="y",
        speak="y",
        vibe_mode="off",
        voice=None,
        provider="elevenlabs",
        model=None,
        vibe=None,
        vibe_tags=None,
    )


def _speech(client: MagicMock) -> HookSpeech:
    return HookSpeech(lambda: client, _LOGGER)


def test_speech_dropped_by_a_call_is_logged_as_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = MagicMock()
    client.synthesize.return_value = SynthesizeResult("r1", dropped="voice_call")
    with caplog.at_level(logging.WARNING, logger=_LOGGER.name):
        _speech(client).speak("hello", _config())
    assert "dropped by voice_call" in caplog.text


def test_speech_that_played_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    client = MagicMock()
    client.synthesize.return_value = SynthesizeResult("r1")
    with caplog.at_level(logging.WARNING, logger=_LOGGER.name):
        _speech(client).speak("hello", _config())
    assert caplog.text == ""


def test_a_chime_dropped_by_a_call_is_logged_and_returned(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = MagicMock()
    client.chime.return_value = PlayResult(dropped="voice_call")
    with caplog.at_level(logging.WARNING, logger=_LOGGER.name):
        result = _speech(client).chime("done")
    assert result.dropped == "voice_call"
    assert "dropped by voice_call" in caplog.text


def test_a_chime_that_played_returns_no_drop() -> None:
    client = MagicMock()
    client.chime.return_value = PlayResult()
    assert _speech(client).chime("done").dropped is None


def test_a_chime_with_no_daemon_is_not_a_drop(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = MagicMock()
    client.chime.side_effect = VoxdConnectionError("refused")
    with caplog.at_level(logging.WARNING, logger=_LOGGER.name):
        result = _speech(client).chime("done")
    assert result.dropped is None
    assert "voxd not running, skipping chime" in caplog.text


def test_speech_names_no_provider_model_or_voice_but_names_its_repo() -> None:
    """The daemon fills them from its held choice; a config provider is not sent."""
    client = MagicMock()
    client.synthesize.return_value = SynthesizeResult("r1")

    _speech(client).speak("hello", _config())

    spec = client.synthesize.call_args.args[1]
    assert (spec.provider, spec.model, spec.voice) == (None, None, None)
    assert spec.repo == str(find_repo_root())


def test_speech_the_daemon_refused_is_logged_and_the_hook_survives(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = MagicMock()
    client.synthesize.side_effect = VoxdRejectionError("no provider is usable")
    with caplog.at_level(logging.WARNING, logger=_LOGGER.name):
        _speech(client).speak("hello", _config())
    assert "no provider is usable" in caplog.text
