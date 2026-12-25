"""Each ``mic`` call acts where its session works, not where the server started."""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from _installers import INSTALLERS
from _settings_daemon import InProcessSettingsDaemon
from fastmcp import Client
from mcp_types import TextContent

import punt_vox.mcp.server as srv
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.dirs import find_config_dir, writable_config_dir
from punt_vox.core.types.session_view import ViewRequest

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.asyncio


def _git_repo(root: Path, *, vox_on: bool) -> Path:
    """Create a repository at *root*, with vox on or never enabled."""
    (root / ".git").mkdir(parents=True)
    if vox_on:
        marker = root / ".punt-labs" / "vox" / "enabled"
        marker.parent.mkdir(parents=True)
        marker.touch()
    return root


@pytest.fixture
def worktree(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return a second repository, where the calling session has moved to."""
    return _git_repo(tmp_path_factory.mktemp("moved") / "worktree", vox_on=True)


@pytest.fixture(autouse=True)
def voxd(
    enabled_repo: Path, worktree: Path, monkeypatch: pytest.MonkeyPatch
) -> MagicMock:
    """Serve the tools from a daemon that writes real settings files."""
    client = MagicMock(spec=VoxClientSync)
    settings = InProcessSettingsDaemon()
    # The suite sends every settings lookup to one directory. These tests are
    # about which directory is used, so they restore the real lookup. A
    # repository with settings of its own inherits none from above it.
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", find_config_dir)
    monkeypatch.setattr("punt_vox.core.dirs.writable_config_dir", writable_config_dir)
    for repo in (enabled_repo, worktree):
        held = repo / ".punt-labs" / "vox" / "vox.local.md"
        held.write_text("---\nspeak: y\n---\n")
    client.session_view.side_effect = settings.session_view
    client.session_settings.side_effect = settings.session_settings
    client.select_voice.side_effect = VoxdConnectionError("voxd is down")
    monkeypatch.setattr(srv, "_voxd_client", lambda: client)
    return client


async def _call(name: str, where: Path, **arguments: object) -> dict[str, object]:
    """Call mic:*name* from a session working in *where*; return its reply."""
    caller = {"session_id": "s1", "agent_id": "42", "cwd": str(where)}
    async with Client(srv.mcp) as client:
        result = await client.call_tool_mcp(name, {**arguments, "_caller": caller})
    [block] = result.content
    assert isinstance(block, TextContent)
    reply: dict[str, object] = json.loads(block.text)
    return reply


def _speak_in(directory: Path) -> str:
    return InProcessSettingsDaemon().session_view(ViewRequest(str(directory))).speak


async def test_a_mute_reaches_the_worktree_the_session_moved_to(
    enabled_repo: Path, worktree: Path
) -> None:
    await _call("speak", worktree, mode="n")
    assert (_speak_in(worktree), _speak_in(enabled_repo)) == ("n", "y")


async def test_an_unmute_reaches_it_too(enabled_repo: Path, worktree: Path) -> None:
    for repo in (enabled_repo, worktree):
        await _call("speak", repo, mode="n")
    await _call("speak", worktree, mode="y")
    assert (_speak_in(worktree), _speak_in(enabled_repo)) == ("y", "n")


@pytest.mark.usefixtures("enabled_repo")
async def test_a_call_from_a_subdirectory_reaches_its_repository(
    worktree: Path,
) -> None:
    (inside := worktree / "src").mkdir()
    await _call("speak", inside, mode="n")
    assert _speak_in(worktree) == "n"


@pytest.mark.usefixtures("enabled_repo")
async def test_status_shows_the_settings_of_the_worktree(worktree: Path) -> None:
    await _call("speak", worktree, mode="n")
    status = await _call("status", worktree)
    assert status["speak"] == "n"
    assert str(status["deciding_file"]).startswith(str(worktree))


@pytest.mark.usefixtures("enabled_repo")
@pytest.mark.parametrize("tool", ["provider", "model", "voice", "status"])
async def test_the_voice_choice_is_the_worktrees(
    worktree: Path, voxd: MagicMock, tool: str
) -> None:
    await _call(tool, worktree)
    assert voxd.select_voice.call_args.args[0].repo == str(worktree)


@pytest.mark.usefixtures("enabled_repo")
async def test_a_repository_with_vox_off_keeps_its_tools_off(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    off = _git_repo(tmp_path_factory.mktemp("off") / "repo", vox_on=False)
    assert (await _call("speak", off, mode="n"))["enabled"] is False


@pytest.mark.usefixtures("enabled_repo")
async def test_enabling_vox_enables_it_in_the_worktree(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    off = _git_repo(tmp_path_factory.mktemp("off") / "repo", vox_on=False)
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q", str(off)], check=True)
    monkeypatch.setattr(srv, "_installers", INSTALLERS)
    reply = await _call("enablement", off, action="enable")
    assert reply.get("repo") == str(off), reply
