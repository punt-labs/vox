"""The real ``vox vibe`` command and prompt hook drive a real voxd.

Every step runs the shipped entry point in its own process, so the vibe and the
reminder's count are seen to live in the daemon and in the repo's settings, not
in any client.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Self, final

import pytest
from _host_tools import GIT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from test_voice_selection_subprocess import espeak_env, running_voxd

from punt_vox.core.config import ConfigStore
from punt_vox.core.vibe_cadence import DEFAULT_THRESHOLD

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.types.vox_config import VoxConfig

pytestmark = pytest.mark.subprocess


@final
class _Session:
    """One Claude Code session in an enabled repo, driven through the CLI."""

    __slots__ = ("_env", "_repo")
    _env: dict[str, str]
    _repo: Path

    def __new__(cls, tmp_path: Path) -> Self:
        self = super().__new__(cls)
        self._env = {**espeak_env(tmp_path)}
        # The settings writer asks git whether vox.local.md is ignored.
        self._env["PATH"] += os.pathsep + os.environ["PATH"]
        self._repo = tmp_path / "repo"
        self._repo.mkdir()
        subprocess.run([GIT, "init", "-q", str(self._repo)], check=True)
        self._seed()
        return self

    def nested(self, name: str) -> Self:
        """Return a session in a directory of the repo with settings of its own."""
        session = super().__new__(type(self))
        session._env = self._env
        session._repo = self._repo / name
        session._repo.mkdir()
        session._seed()
        return session

    def _seed(self) -> None:
        store = ConfigStore(self._repo / ".punt-labs" / "vox")
        store.write_fields({"notify": "y", "speak": "y"})

    @property
    def env(self) -> dict[str, str]:
        return self._env

    def settings(self) -> VoxConfig:
        """Read the repo's settings files afresh."""
        return ConfigStore(self._repo / ".punt-labs" / "vox").read()

    def vox(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run ``vox`` in the repo, with the payload a hook would be given."""
        payload = json.dumps({"cwd": str(self._repo), "session_id": "s"})
        return subprocess.run(
            [sys.executable, "-m", "punt_vox", *args],
            cwd=self._repo,
            env=self._env,
            input=payload,
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )

    def server(self) -> StdioServerParameters:
        """Return how a harness starts this repo's MCP server."""
        return StdioServerParameters(
            command=sys.executable,
            args=["-m", "punt_vox", "mcp"],
            env=self._env,
            cwd=self._repo,
        )

    def prompt(self) -> bool:
        """Submit one prompt; return whether the hook emitted the reminder."""
        done = self.vox("hook", "vibe-nudge")
        assert done.returncode == 0, done.stderr
        return "Vibe check" in done.stdout


def test_the_vibe_command_changes_the_vibe_through_voxd(tmp_path: Path) -> None:
    session = _Session(tmp_path)
    with running_voxd(session.env):
        assert session.vox("vibe", "calm").returncode == 0
        assert (session.settings().vibe_mode, session.settings().vibe) == (
            "manual",
            "calm",
        )
        assert session.vox("vibe", "off").returncode == 0
        assert (session.settings().vibe_mode, session.settings().vibe) == ("off", None)


def test_the_vibe_command_without_voxd_fails_and_changes_nothing(
    tmp_path: Path,
) -> None:
    session = _Session(tmp_path)
    before = session.settings()
    refused = session.vox("vibe", "calm")
    assert refused.returncode == 1
    assert "Error:" in refused.stdout + refused.stderr
    assert session.settings() == before


def test_the_reminder_lands_on_the_nth_prompt_across_a_daemon_restart(
    tmp_path: Path,
) -> None:
    session = _Session(tmp_path)
    with running_voxd(session.env):
        assert session.vox("vibe", "auto").returncode == 0
        assert [session.prompt() for _ in range(2)] == [False, False]
    with running_voxd(session.env):
        rest = [session.prompt() for _ in range(DEFAULT_THRESHOLD - 2)]
        assert rest == [False] * (DEFAULT_THRESHOLD - 3) + [True]


def test_prompts_submitted_together_are_each_counted(tmp_path: Path) -> None:
    session = _Session(tmp_path)
    with running_voxd(session.env):
        assert session.vox("vibe", "auto").returncode == 0
        with ThreadPoolExecutor(DEFAULT_THRESHOLD) as pool:
            submitted = [pool.submit(session.prompt) for _ in range(DEFAULT_THRESHOLD)]
        assert sum(prompt.result() for prompt in submitted) == 1
        assert session.settings().vibe_nudge_turns == 0


def test_a_session_below_the_repo_root_uses_the_settings_it_reads(
    tmp_path: Path,
) -> None:
    session = _Session(tmp_path)
    root_settings = session.settings()
    nested = session.nested("pkg")
    with running_voxd(session.env):
        assert nested.vox("vibe", "calm").returncode == 0
        assert nested.settings().vibe == "calm"
        assert nested.vox("vibe", "auto").returncode == 0
        assert nested.prompt() is False
        assert nested.settings().vibe_nudge_turns == 1
    assert session.settings() == root_settings


def test_the_session_end_hook_starts_the_count_over(tmp_path: Path) -> None:
    session = _Session(tmp_path)
    with running_voxd(session.env):
        assert session.vox("vibe", "auto").returncode == 0
        session.prompt()
        assert session.settings().vibe_nudge_turns == 1
        assert session.vox("hook", "session-end").returncode == 0
        assert session.settings().vibe_nudge_turns == 0


def test_the_prompt_hook_without_voxd_is_silent_and_counts_nothing(
    tmp_path: Path,
) -> None:
    session = _Session(tmp_path)
    before = session.settings()
    assert session.prompt() is False
    assert session.settings() == before


async def test_vibe_tool_changes_made_without_voxd_land_when_it_returns(
    tmp_path: Path,
) -> None:
    """The mode, then the mood: both are kept, and land in that order."""
    session = _Session(tmp_path)
    assert session.vox("enable").returncode == 0
    async with (
        asyncio.timeout(120),
        stdio_client(session.server()) as (rx, tx),
        ClientSession(rx, tx) as client,
    ):
        await client.initialize()
        await client.call_tool("vibe", {"mode": "auto"})
        await client.call_tool("vibe", {"mood": "calm", "tags": "[calm]"})
        assert session.settings().vibe is None
        with running_voxd(session.env):
            while session.settings().vibe != "calm":
                await asyncio.sleep(0.2)
    settings = session.settings()
    assert (settings.vibe_mode, settings.vibe_tags) == ("auto", "[calm]")
