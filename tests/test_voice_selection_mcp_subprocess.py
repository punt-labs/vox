"""The real MCP server sets provider, model and voice on a real voxd.

The daemon is the one ``test_voice_selection_subprocess`` runs: an empty home and
one fake ``espeak-ng``, so espeak is the only usable provider. ``vox mcp`` runs in
a throwaway git repo over stdio and finds the daemon through the same home; each
tool call is a real MCP ``tools/call``.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from _host_tools import GIT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from test_voice_selection_subprocess import espeak_env, running_voxd

if TYPE_CHECKING:
    from collections.abc import Mapping

pytestmark = pytest.mark.subprocess


def vox_command() -> Path:
    """Return the ``vox`` command of the environment the tests run in."""
    return Path(sys.executable).parent / "vox"


def vox_repo(parent: Path, name: str, env: Mapping[str, str]) -> Path:
    """Make a git repo with vox enabled; the tools refuse a repo where it is off."""
    repo = parent / name
    repo.mkdir()
    subprocess.run([GIT, "init", "--quiet", str(repo)], env=dict(env), check=True)
    subprocess.run(
        [str(vox_command()), "enable"], env=dict(env), cwd=repo, check=True, timeout=60
    )
    return repo


async def _call(
    session: ClientSession, tool: str, arguments: Mapping[str, object] | None = None
) -> dict[str, object]:
    """Call *tool* and return the JSON its reply carries."""
    reply = await session.call_tool(tool, dict(arguments or {}))
    block = reply.content[0]
    assert block.type == "text"
    return cast("dict[str, object]", json.loads(block.text))


def mcp_server(env: Mapping[str, str], cwd: Path) -> StdioServerParameters:
    return StdioServerParameters(
        command=str(vox_command()), args=["mcp"], env=dict(env), cwd=cwd
    )


async def test_provider_model_voice_through_the_mcpmcp_server(tmp_path: Path) -> None:
    """Each tool sends one partial request; the whole triple reads back from voxd."""
    env = espeak_env(tmp_path)
    repo = vox_repo(tmp_path, "repo", env)
    with running_voxd(env):
        async with (
            stdio_client(mcp_server(env, repo)) as (rx, tx),
            ClientSession(rx, tx) as session,
        ):
            await session.initialize()

            provider = await _call(session, "provider", {"name": "espeak"})
            assert provider == {
                "provider": "espeak",
                "model": "",
                "voice": "en",
                "result": "ok",
                "reselected": False,
                "message": "",
            }

            no_model = await _call(session, "model", {"name": "nonesuch"})
            assert no_model["result"] == "unknownModel"
            assert no_model["provider"] == "espeak"
            assert "error" in no_model

            voice = await _call(session, "voice", {"name": "english"})
            assert voice["result"] == "ok"
            assert voice["voice"] == "english"

            listed = await _call(session, "voice")
            assert listed["provider"] == "espeak"
            assert listed["current"] == "english"

            current = await _call(session, "provider")
            assert current["current"] == "espeak"


async def test_a_refusal_carries_the_code_and_leaves_the_choice(
    tmp_path: Path,
) -> None:
    """A provider with no credentials is refused with ``noCredentials``."""
    env = espeak_env(tmp_path)
    repo = vox_repo(tmp_path, "repo", env)
    with running_voxd(env):
        async with (
            stdio_client(mcp_server(env, repo)) as (rx, tx),
            ClientSession(rx, tx) as session,
        ):
            await session.initialize()
            await _call(session, "voice", {"name": "english"})

            refused = await _call(session, "provider", {"name": "elevenlabs"})

            assert refused["result"] == "noCredentials"
            assert refused["voice"] == "english"
            assert "error" in refused


async def test_one_repos_choice_is_not_anothers(tmp_path: Path) -> None:
    """A voice set from one repo leaves a second repo on the machine default."""
    env = espeak_env(tmp_path)
    first, second = vox_repo(tmp_path, "first", env), vox_repo(tmp_path, "second", env)
    with running_voxd(env):
        async with (
            stdio_client(mcp_server(env, first)) as (rx, tx),
            ClientSession(rx, tx) as session,
        ):
            await session.initialize()
            await _call(session, "voice", {"name": "english"})
        async with (
            stdio_client(mcp_server(env, second)) as (rx, tx),
            ClientSession(rx, tx) as session,
        ):
            await session.initialize()
            assert (await _call(session, "voice"))["current"] == "en"
