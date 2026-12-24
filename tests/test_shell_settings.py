"""Tests for punt_vox.cli.shell_settings -- the settings a ``vox`` command goes by."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from punt_vox.cli.output_formatter import OutputFormatter
from punt_vox.cli.shell_settings import ShellSettings
from punt_vox.cli.synthesis import CliSynthesis
from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.types.session_view import SessionView, ViewRequest
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.vibe_state import VibeState

if TYPE_CHECKING:
    from collections.abc import Iterator
    from unittest.mock import MagicMock

_CLIENT = "punt_vox.cli.shell_settings.VoxClientSync"


@pytest.fixture
def ask() -> Iterator[MagicMock]:
    """Stand in for the daemon's answer to ``session_view``."""
    with patch(_CLIENT) as client:
        yield client.return_value.session_view


@pytest.mark.parametrize("session", [None, "s"])
def test_it_asks_for_the_directory_and_session_it_runs_in(
    ask: MagicMock, monkeypatch: pytest.MonkeyPatch, session: str | None
) -> None:
    if session is not None:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)
    ShellSettings().view()
    ask.assert_called_once_with(ViewRequest(str(Path.cwd()), session))


def test_speech_carries_the_tags_in_force(ask: MagicMock) -> None:
    ask.return_value = SessionView(vibe=VibeState("manual", "calm", "[calm]"))
    _, spec = CliSynthesis(OutputFormatter()).prepare("hi", None, SynthesisSpec())
    assert spec.vibe_tags == "[calm]"


def test_speech_goes_on_without_tags_when_voxd_cannot_say(
    ask: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    ask.side_effect = VoxdConnectionError("refused")
    with caplog.at_level(logging.WARNING):
        _, spec = CliSynthesis(OutputFormatter()).prepare("hi", None, SynthesisSpec())
    assert spec.vibe_tags is None
    assert "refused" in caplog.text
