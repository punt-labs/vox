"""Real headless Claude Code makes music like a saved album, asked as a user asks."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from e2e.fake_elevenlabs import FakeElevenLabs
from e2e.made_album import library, make, rows, vox_frames
from e2e.private_vox import PrivateVox, write_tone

from roundtrip.claude_session import ClaudeSession

logger = logging.getLogger(__name__)

pytestmark = [pytest.mark.agent, pytest.mark.roundtrip]

_PLUGIN = Path(__file__).resolve().parents[2] / "plugin"
_BIN = Path(sys.executable).parent
# As a user says it: no tool, no argument, and nothing of what the record is for.
_ASKED = "Make something like Dawn Patrol, but slower."
_DAWN = {
    "base_prompt": "Warm analog synthwave, instrumental, loopable, 110 BPM",
    "style": "synthwave",
    "vibe": "calm",
}


@pytest.fixture
def elevenlabs(tmp_path: Path) -> Iterator[FakeElevenLabs]:
    """Run a stand-in for ElevenLabs, so that the agent's music costs nothing."""
    tone = tmp_path / "tone.mp3"
    write_tone(tone, 330, 2.0)
    with FakeElevenLabs((tone.read_bytes(),), tmp_path) as fake:
        yield fake


@pytest.fixture
def vox(elevenlabs: FakeElevenLabs) -> Iterator[PrivateVox]:
    """Run a private daemon; it alone gets the proxy settings of the stand-in."""
    with PrivateVox.temporary(_BIN / "vox", elevenlabs.env) as private:
        private.start()
        yield private


def _ask(claude: str, vox: PrivateVox, kept_from: dict[str, str]) -> ClaudeSession:
    """Put the user's request to Claude Code with the plugin and its hooks loaded."""
    api_key = os.environ["ANTHROPIC_API_KEY"]
    env = {key: value for key, value in vox.env.items() if key not in kept_from}
    done = subprocess.run(
        [
            *(claude, "-p"),
            *("--setting-sources", ""),
            *("--permission-mode", "dontAsk"),
            *("--permission-prompts", "none"),
            *("--model", "haiku"),
            *("--max-turns", "30"),
            *("--max-budget-usd", "1.00"),
            "--no-session-persistence",
            *("--output-format", "stream-json"),
            "--verbose",
            *("--tools", "Skill,Read,Glob"),
            *("--allowedTools", "Skill,Read,Glob,mcp__plugin_vox-dev_mic"),
            *("--plugin-dir", str(_PLUGIN)),
        ],
        input=_ASKED,
        cwd=vox.home,
        env=env
        | {
            "PATH": f"{_BIN}{os.pathsep}{env['PATH']}",
            "ANTHROPIC_API_KEY": api_key,
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            # Without these a cold first turn may not be offered the plugin's tools.
            "ENABLE_TOOL_SEARCH": "false",
            "CLAUDE_CODE_MCP_STARTUP_WAIT_MS": "30000",
        },
        capture_output=True,
        text=True,
        timeout=480,
        check=False,
    )
    return ClaudeSession(done, api_key)


def test_an_agent_makes_music_like_a_saved_album(
    claude: str, vox: PrivateVox, elevenlabs: FakeElevenLabs
) -> None:
    dawn = make(vox, _DAWN, "--title", "Dawn Patrol")
    before = set(library(vox).rglob("*.mp3"))

    cost = _ask(claude, vox, elevenlabs.env).cost()

    logger.info("Claude cost=$%.4f", cost)
    vox.wait_for(
        lambda: not any(row["making"] for row in rows(vox.music("list"), "programs")),
        "the tracks to be made",
    )
    made = [vox_frames(audio) for audio in set(library(vox).rglob("*.mp3")) - before]
    assert made, "Claude made no music"
    for frames in made:
        assert frames.get("vox based on id") == dawn
        assert "like Dawn Patrol, but slower" in frames.get("vox request", "")
        assert frames["vox base prompt"] != _DAWN["base_prompt"]
