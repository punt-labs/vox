"""Real headless Claude Code drives vox's plugin and verifies its recorded speech."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from _host_tools import VOXD

from punt_vox.core.paths import recordings_dir, run_dir
from roundtrip.backends import load_whisper, whisper_transcript
from roundtrip.claude_session import ClaudeSession
from roundtrip.oracle import THRESHOLD, assert_transcript, decode

logger = logging.getLogger(__name__)

pytestmark = [pytest.mark.agent, pytest.mark.roundtrip]

_PLUGIN = Path(__file__).resolve().parents[2] / "plugin"
_RECORDING = "nightly-agent.mp3"
_TEXT = "The garden gate is open. Please bring the flowers inside."


@pytest.fixture
def claude() -> str:
    executable = shutil.which("claude")
    missing = [
        command
        for command in ("voxd", "vox", "espeak-ng", "ffmpeg")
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


@pytest.fixture
def vox_daemon(tmp_path: Path) -> Iterator[dict[str, str]]:
    env = {
        "HOME": str(Path.home()),  # tests/conftest.py's per-test HOME
        "PATH": os.pathsep.join((str(Path(sys.executable).parent), os.environ["PATH"])),
        "PUNT_TELEMETRY": "off",
    }
    project_config = tmp_path / ".punt-labs" / "vox"
    project_config.mkdir(parents=True)
    (project_config / "vox.md").write_text(
        "---\nprovider: espeak\n---\n", encoding="utf-8"
    )
    port_file = run_dir() / "serve.port"
    log = tmp_path / "voxd.log"
    with (
        log.open("w", encoding="utf-8") as output,
        subprocess.Popen(
            [VOXD.found_on(env["PATH"]), "--host", "127.0.0.1", "--port", "0"],
            cwd=tmp_path,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        ) as daemon,
    ):
        try:
            deadline = time.monotonic() + 15
            while not port_file.is_file():
                if daemon.poll() is not None or time.monotonic() >= deadline:
                    pytest.fail(
                        f"voxd did not bind:\n{log.read_text(encoding='utf-8')}"
                    )
                time.sleep(0.05)
            yield env
        finally:
            daemon.terminate()
            try:
                daemon.wait(timeout=5)
            except subprocess.TimeoutExpired:
                daemon.kill()


async def test_agent_plugin_roundtrip(
    claude: str, vox_daemon: dict[str, str], tmp_path: Path
) -> None:
    try:
        model = load_whisper()
    except pytest.skip.Exception as exc:
        if os.environ.get("VOX_AGENT_REQUIRE") == "1":
            pytest.fail(f"Agent tier requires Whisper: {exc}")
        raise
    manifest = json.loads((_PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    tool = f"mcp__plugin_{manifest['name']}_mic__rec"
    api_key = os.environ["ANTHROPIC_API_KEY"]
    result = subprocess.run(
        [
            claude,
            "-p",
            "--setting-sources",
            "",
            "--settings",
            '{"disableAllHooks":true}',
            "--permission-mode",
            "dontAsk",
            "--permission-prompts",
            "none",
            "--model",
            "haiku",
            "--max-turns",
            "2",
            "--max-budget-usd",
            # A run that made its one call has measured $0.015-0.022, but a
            # cold first run went past $0.05 after the call and failed.
            "0.10",
            "--no-session-persistence",
            "--output-format",
            "stream-json",
            "--verbose",
            "--tools",
            "",
            "--allowedTools",
            tool,
            "--plugin-dir",
            str(_PLUGIN),
        ],
        input=(
            f"Call {tool} exactly once with subcommand 'new', name '{_RECORDING}', "
            f"and text '{_TEXT}'. Make the tool call; do not just describe it."
        ),
        cwd=tmp_path,
        env=vox_daemon
        | {
            "ANTHROPIC_API_KEY": api_key,
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "ENABLE_TOOL_SEARCH": "false",
            # claude -p does not wait for a plugin's MCP server before the
            # first turn. On a cold runner vox's server is still pending then,
            # its tool is not offered, and the model ends the session without
            # calling it. This makes the first turn wait for the server.
            "CLAUDE_CODE_MCP_STARTUP_WAIT_MS": "30000",
        },
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    cost = ClaudeSession(result, api_key).verified_cost(tool)
    path = recordings_dir() / _RECORDING
    assert path.is_file(), "Claude did not create a recording via the vox plugin"
    decode(path)
    actual = await whisper_transcript(model, path)
    error = assert_transcript(_TEXT, actual, THRESHOLD)
    logger.info("agent WER=%.4f limit=%s; Claude cost=$%.4f", error, THRESHOLD, cost)
    with pytest.raises(AssertionError, match="WER"):
        assert_transcript(_TEXT.replace("garden", "wooden"), actual, THRESHOLD)
