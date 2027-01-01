"""Load the CPU model and find Claude Code only for the checks that ask for them."""

from __future__ import annotations

import os
import shutil

import pytest

from roundtrip.backends import WhisperModel, load_whisper


@pytest.fixture(scope="session")
def whisper_model() -> WhisperModel:
    return load_whisper()


@pytest.fixture
def claude() -> str:
    """Return the path of Claude Code; skip without what the agent tier needs."""
    executable = shutil.which("claude")
    missing = [
        command
        for command in ("voxd", "vox", "espeak-ng", "ffmpeg", "mpv", "jq")
        if shutil.which(command) is None
    ]
    if executable is None:
        missing.append("claude")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        missing.append("ANTHROPIC_API_KEY")
    if missing:
        reason = f"Agent tier requires: {', '.join(missing)}"
        if os.environ.get("VOX_AGENT_REQUIRE") == "1":
            pytest.fail(reason)
        pytest.skip(reason)
    assert executable is not None
    return executable
