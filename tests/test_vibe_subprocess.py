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
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

import pytest
from _host_tools import GIT
from e2e.silent_players import SilentPlayers
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from test_voice_selection_subprocess import espeak_env, running_voxd

from punt_vox.core.config import ConfigStore
from punt_vox.core.vibe_cadence import DEFAULT_THRESHOLD
from punt_vox.daemon.session_settings.session_record import RETENTION_SECONDS
from punt_vox.daemon.session_settings.sessions import SessionStore

if TYPE_CHECKING:
    from punt_vox.core.types.vox_config import VoxConfig

pytestmark = pytest.mark.subprocess

# The script the plugin runs before each mic tool call.
_NAME_CALLER = Path(__file__).resolve().parents[1] / "plugin/hooks/name-caller.sh"

# The applet's own service and client, without the Lux window: argv is the repo root.
_CLICK_VOICE_OFF = """
import sys
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.repo_config import RepoConfig
from punt_vox.panel.control_events import SPEAK_SPEC
from punt_vox.panel.service import VoxPanelService
from punt_vox.panel.topics import PanelTopic
panel = VoxPanelService(VoxClientSync(), RepoConfig(durable_only=True), sys.argv[1])
panel.prefetch()
off = next(i for i in range(2) if SPEAK_SPEC.code_for_index(i) == "n")
panel.apply_event(PanelTopic.SPEAK, {"value": off})
"""


@final
class _Session:
    """One Claude Code session in an enabled repo, driven through the CLI."""

    __slots__ = ("_env", "_id", "_players", "_repo")
    _env: dict[str, str]
    _id: str
    _players: SilentPlayers
    _repo: Path

    def __new__(cls, tmp_path: Path) -> Self:
        self = super().__new__(cls)
        self._env = {**espeak_env(tmp_path)}
        silent = tmp_path / "silent"
        silent.mkdir()
        self._players = SilentPlayers(silent)
        # The settings writer asks git whether vox.local.md is ignored.
        self._env["PATH"] += os.pathsep + self._players.path
        self._id = "s"
        self._repo = tmp_path / "repo"
        self._repo.mkdir()
        subprocess.run([GIT, "init", "-q", str(self._repo)], check=True)
        self._seed()
        return self

    def nested(self, name: str) -> Self:
        """Return a session in a directory of the repo with settings of its own."""
        session = super().__new__(type(self))
        session._env = self._env
        session._players = self._players
        session._id = self._id
        session._repo = self._repo / name
        session._repo.mkdir()
        session._seed()
        return session

    def beside(self, session_id: str) -> Self:
        """Return another session open in the same directory at the same time."""
        session = super().__new__(type(self))
        session._env = self._env
        session._players = self._players
        session._id = session_id
        session._repo = self._repo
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

    @property
    def root(self) -> Path:
        """Return the directory this session works in."""
        return self._repo

    @property
    def local_file(self) -> Path:
        """Return the settings file voxd writes for this session."""
        return self._repo / ".punt-labs" / "vox" / "vox.local.md"

    def click_voice_off(self, root: Path) -> None:
        """Turn Voice off in a panel started from this session's directory."""
        subprocess.run(
            [sys.executable, "-c", _CLICK_VOICE_OFF, str(root)],
            cwd=self._repo,
            env=self._env,
            timeout=60,
            check=True,
        )

    def vox(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run ``vox`` in the repo, with the payload a hook would be given."""
        return self._run(self._env, *args)

    def bash(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run ``vox`` as this session's own Bash tool runs a command."""
        return self._run({**self._env, "CLAUDE_CODE_SESSION_ID": self._id}, *args)

    def vibe(self) -> tuple[object, object, object]:
        """Return the mode, mood and tags ``vox status`` shows in this session."""
        done = self.bash("status", "--json")
        assert done.returncode == 0, done.stderr
        shown: dict[str, object] = json.loads(done.stdout)
        return shown["vibe_mode"], shown["vibe"], shown["vibe_tags"]

    def _run(self, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
        payload = json.dumps({"cwd": str(self._repo), "session_id": self._id})
        return subprocess.run(
            [sys.executable, "-m", "punt_vox", *args],
            cwd=self._repo,
            env=env,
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

    def stamped(self, **arguments: str) -> dict[str, object]:
        """Return *arguments* as the plugin's hook sends them on for this session."""
        payload = {
            "session_id": self._id,
            "cwd": str(self._repo),
            "tool_input": arguments,
        }
        done = subprocess.run(
            ["/bin/bash", str(_NAME_CALLER)],
            input=json.dumps(payload),
            env={
                **self._env,
                "PATH": f"{Path(sys.executable).parent}{os.pathsep}{self._env['PATH']}",
                "CLAUDE_PID": str(os.getpid()),
            },
            text=True,
            capture_output=True,
            timeout=60,
            check=True,
        )
        answer = json.loads(done.stdout)["hookSpecificOutput"]
        updated: dict[str, object] = answer["updatedInput"]
        return updated

    @property
    def chimes(self) -> list[str]:
        """Return the sound file of each chime voxd has played."""
        return [call.rpartition("/")[2] for call in self._players.calls]

    def wait_for_chime(self) -> None:
        """Wait for a chime: the stop hook returns before voxd is asked for it."""
        deadline = time.monotonic() + 30
        while not self.chimes:
            assert time.monotonic() < deadline, "voxd played no chime"
            time.sleep(0.05)

    @property
    def turns(self) -> int:
        """Return the prompts voxd has counted for this session."""
        return SessionStore(self._records).get(self._id).turns

    def age(self) -> None:
        """Date this session's record as last used when the retention began."""
        record = SessionStore(self._records).get(self._id)
        then = time.time() - RETENTION_SECONDS
        SessionStore(self._records, lambda: then).put(self._id, record)

    @property
    def _records(self) -> Path:
        return Path(self._env["HOME"]) / ".punt-labs" / "vox" / "sessions.json"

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


def test_a_vibe_set_in_one_session_stays_in_it(tmp_path: Path) -> None:
    first = _Session(tmp_path)
    second = first.beside("t")
    with running_voxd(first.env):
        assert first.bash("vibe", "calm").returncode == 0
        assert first.vibe() == ("manual", "calm", "[calm]")
        assert second.vibe() == ("auto", None, None)


def test_a_session_keeps_its_vibe_when_a_shell_changes_the_default(
    tmp_path: Path,
) -> None:
    first = _Session(tmp_path)
    second = first.beside("t")
    with running_voxd(first.env):
        assert first.bash("vibe", "calm").returncode == 0
        assert first.vox("vibe", "off").returncode == 0
    with running_voxd(first.env):
        assert first.vibe() == ("manual", "calm", "[calm]")
        assert second.vibe() == ("off", None, None)


def test_a_session_unused_past_the_retention_goes_by_the_default(
    tmp_path: Path,
) -> None:
    session = _Session(tmp_path)
    with running_voxd(session.env):
        assert session.bash("vibe", "calm").returncode == 0
        assert session.vibe() == ("manual", "calm", "[calm]")
        session.age()
        assert session.vibe() == ("auto", None, None)


def test_a_session_that_chose_manual_is_not_reminded(tmp_path: Path) -> None:
    first = _Session(tmp_path)
    second = first.beside("t")
    with running_voxd(first.env):
        assert first.bash("vibe", "calm").returncode == 0
        assert not any(first.prompt() for _ in range(DEFAULT_THRESHOLD))
        prompts = [second.prompt() for _ in range(DEFAULT_THRESHOLD)]
    assert prompts == [False] * (DEFAULT_THRESHOLD - 1) + [True]


def test_naming_a_mode_starts_that_sessions_count_over(tmp_path: Path) -> None:
    first = _Session(tmp_path)
    second = first.beside("t")
    with running_voxd(first.env):
        first.prompt()
        second.prompt()
        assert first.bash("vibe", "auto").returncode == 0
        assert (first.turns, second.turns) == (0, 1)


def test_two_sessions_in_one_repo_each_count_their_own_prompts(
    tmp_path: Path,
) -> None:
    first = _Session(tmp_path)
    second = first.beside("t")
    with running_voxd(first.env):
        early = [first.prompt() for _ in range(DEFAULT_THRESHOLD - 1)]
        assert early == [False] * (DEFAULT_THRESHOLD - 1)
        assert second.prompt() is False
        assert first.prompt() is True


def test_one_session_ending_leaves_the_count_of_another(tmp_path: Path) -> None:
    first = _Session(tmp_path)
    second = first.beside("t")
    with running_voxd(first.env):
        for _ in range(DEFAULT_THRESHOLD - 1):
            assert first.prompt() is False
        assert second.vox("hook", "session-end").returncode == 0
        assert first.prompt() is True


def test_prompts_submitted_together_are_each_counted(tmp_path: Path) -> None:
    session = _Session(tmp_path)
    with running_voxd(session.env):
        assert session.vox("vibe", "auto").returncode == 0
        with ThreadPoolExecutor(DEFAULT_THRESHOLD) as pool:
            submitted = [pool.submit(session.prompt) for _ in range(DEFAULT_THRESHOLD)]
        assert sum(prompt.result() for prompt in submitted) == 1
        assert session.turns == 0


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
        assert nested.turns == 1
    assert session.settings() == root_settings


def test_a_panel_change_lands_in_the_settings_its_session_reads(
    tmp_path: Path,
) -> None:
    session = _Session(tmp_path)
    nested = session.nested("pkg")
    with running_voxd(session.env):
        nested.click_voice_off(tmp_path / "repo")
    assert (nested.settings().speak, session.settings().speak) == ("n", "y")


def test_a_muted_session_counts_no_prompt(tmp_path: Path) -> None:
    session = _Session(tmp_path)
    with running_voxd(session.env):
        assert session.prompt() is False
        assert session.turns == 1
        assert session.vox("speak", "off").returncode == 0
        assert [session.prompt() for _ in range(DEFAULT_THRESHOLD)].count(True) == 0
        assert session.turns == 1


def test_a_settings_file_with_no_closing_fence_is_left_as_it_was(
    tmp_path: Path,
) -> None:
    session = _Session(tmp_path)
    original = '---\nnotify: "y"\nvoice: "roger"\n'
    session.local_file.write_text(original, encoding="utf-8")
    with running_voxd(session.env):
        assert session.prompt() is False
        assert session.vox("vibe", "calm").returncode == 1
    assert session.local_file.read_text(encoding="utf-8") == original


def test_the_session_end_hook_starts_the_count_over(tmp_path: Path) -> None:
    session = _Session(tmp_path)
    with running_voxd(session.env):
        assert session.vox("vibe", "auto").returncode == 0
        session.prompt()
        assert session.turns == 1
        assert session.vox("hook", "session-end").returncode == 0
        assert session.turns == 0


def test_the_prompt_hook_without_voxd_is_silent_and_counts_nothing(
    tmp_path: Path,
) -> None:
    session = _Session(tmp_path)
    before = session.settings()
    assert session.prompt() is False
    assert session.settings() == before


def test_the_stop_hook_goes_by_the_settings_voxd_holds(tmp_path: Path) -> None:
    """It asks for a summary, chimes once muted, and is silent with voxd down."""
    session = _Session(tmp_path)
    assert session.vox("enable").returncode == 0
    with running_voxd(session.env):
        assert json.loads(session.vox("hook", "stop").stdout)["decision"] == "block"
        session.click_voice_off(session.root)
        assert session.chimes == []
        assert session.vox("hook", "stop").stdout == ""
        session.wait_for_chime()
    silent = session.vox("hook", "stop")
    assert (silent.returncode, silent.stdout) == (0, "")
    assert session.chimes == ["chime_done.mp3"]


def test_notify_off_keeps_vox_enabled_and_voice_as_it_was(tmp_path: Path) -> None:
    session = _Session(tmp_path)
    assert session.vox("enable").returncode == 0
    with running_voxd(session.env):
        done = session.vox("notify", "off")
        assert (done.returncode, done.stdout) == (0, "Notify: Off.\n")
        assert session.vox("hook", "stop").stdout == ""
    with running_voxd(session.env):
        shown = json.loads(session.vox("status", "--json").stdout)
        assert (shown["enabled"], shown["notify"], shown["speak"]) == (True, "n", "y")
        assert "Notify:    Off\nVoice:     On\n" in session.vox("status").stdout


def test_voice_off_keeps_notify_as_it_was(tmp_path: Path) -> None:
    session = _Session(tmp_path)
    assert session.vox("enable").returncode == 0
    with running_voxd(session.env):
        assert session.vox("notify", "continuous").returncode == 0
        assert session.vox("speak", "off").returncode == 0
    with running_voxd(session.env):
        shown = json.loads(session.vox("status", "--json").stdout)
        assert (shown["enabled"], shown["notify"], shown["speak"]) == (True, "c", "n")
        text = session.vox("status").stdout
        assert "Notify:    Continuous\nVoice:     Off\n" in text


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
        await client.call_tool("vibe", session.stamped(mode="auto"))
        await client.call_tool("vibe", session.stamped(mood="calm", tags="[calm]"))
        with running_voxd(session.env):
            while session.vibe() != ("auto", "calm", "[calm]"):
                await asyncio.sleep(0.2)
            assert session.beside("t").vibe() == ("auto", None, None)


async def _status(
    client: ClientSession, arguments: dict[str, object]
) -> dict[str, object]:
    """Return what ``mic:status`` shows the caller in *arguments*."""
    reply = await client.call_tool("status", arguments)
    block = reply.content[0]
    assert block.type == "text"
    reading: dict[str, object] = json.loads(block.text)
    return reading


async def _shown(client: ClientSession, arguments: dict[str, object]) -> object:
    """Return the mood ``mic:status`` shows the caller in *arguments*."""
    return (await _status(client, arguments))["vibe"]


async def test_two_sessions_tool_calls_keep_their_own_vibes(tmp_path: Path) -> None:
    """Both go through one server, so only the stamped caller tells them apart."""
    session = _Session(tmp_path)
    other = session.beside("t")
    assert session.vox("enable").returncode == 0
    with running_voxd(session.env):
        async with (
            asyncio.timeout(120),
            stdio_client(session.server()) as (rx, tx),
            ClientSession(rx, tx) as client,
        ):
            await client.initialize()
            await client.call_tool("vibe", session.stamped(mood="calm"))
            await client.call_tool("vibe", other.stamped(mood="wired"))
            refused = await client.call_tool("vibe", {"mood": "forged"})
            assert refused.is_error
            assert await _shown(client, session.stamped()) == "calm"
            assert await _shown(client, other.stamped()) == "wired"
            assert await _shown(client, {}) is None
        assert (session.vibe()[1], other.vibe()[1]) == ("calm", "wired")


async def test_tags_for_one_utterance_leave_the_session_vibe_alone(
    tmp_path: Path,
) -> None:
    session = _Session(tmp_path)
    assert session.vox("enable").returncode == 0
    async with (
        asyncio.timeout(120),
        stdio_client(session.server()) as (rx, tx),
        ClientSession(rx, tx) as client,
    ):
        await client.initialize()
        with running_voxd(session.env):
            await client.call_tool("vibe", session.stamped(mood="calm", tags="[calm]"))
            once = session.stamped(text="Proof.", vibe_tags="[excited]")
            spoken = await client.call_tool("unmute", once)
            assert not spoken.is_error
            # A call with no caller still speaks.
            assert not (await client.call_tool("unmute", {"text": "Again."})).is_error
            assert session.vibe() == ("auto", "calm", "[calm]")
        reading = await _status(client, session.stamped())
        assert (reading["notify"], reading["vibe_mode"]) == ("unknown", "unknown")
