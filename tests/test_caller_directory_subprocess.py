"""A mute reaches the worktree a session moved to, through the real programs.

``vox mcp`` runs in the main checkout, as it does when Claude Code started there.
Each call is stamped by the plugin's own hook script, given the payload Claude
Code sends it, and a real voxd writes the settings.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from mcp import ClientSession
from mcp.client.stdio import stdio_client
from test_voice_selection_mcp_subprocess import mcp_server, vox_command, vox_repo
from test_voice_selection_subprocess import espeak_env, running_voxd

if TYPE_CHECKING:
    from collections.abc import Mapping

pytestmark = pytest.mark.subprocess

_HOOK = Path(__file__).parents[1] / "plugin" / "hooks" / "name-caller.sh"


def _stamped(mode: str, cwd: Path, env: Mapping[str, str]) -> dict[str, object]:
    """Return the arguments of ``mic:speak`` as the hook sends them on."""
    call = {"session_id": "s1", "cwd": str(cwd), "tool_input": {"mode": mode}}
    done = subprocess.run(
        ["/bin/bash", str(_HOOK)],
        input=json.dumps(call),
        env={
            **env,
            "PATH": f"{vox_command().parent}{os.pathsep}{env['PATH']}",
            "CLAUDE_PID": str(os.getpid()),
        },
        text=True,
        capture_output=True,
        timeout=60,
        check=True,
    )
    answer = json.loads(done.stdout)["hookSpecificOutput"]
    return cast("dict[str, object]", answer["updatedInput"])


def _speak_mode(cwd: Path, env: Mapping[str, str]) -> str:
    """Return the speak mode ``vox status`` shows in *cwd*."""
    done = subprocess.run(
        [str(vox_command()), "--json", "status"],
        cwd=cwd,
        env=dict(env),
        text=True,
        capture_output=True,
        timeout=60,
        check=True,
    )
    return str(json.loads(done.stdout)["speak"])


async def test_a_mute_reaches_the_worktree_and_an_unmute_lifts_it(
    tmp_path: Path,
) -> None:
    env = espeak_env(tmp_path)
    main = vox_repo(tmp_path, "main", env)
    worktree = vox_repo(tmp_path, "worktree", env)
    with running_voxd(env):
        async with (
            stdio_client(mcp_server(env, main)) as (rx, tx),
            ClientSession(rx, tx) as session,
        ):
            await session.initialize()
            # Set in both: a repo with no settings inherits those above it.
            for repo in (main, worktree):
                await session.call_tool("speak", _stamped("y", repo, env))
            seen: list[tuple[str, str]] = []
            for mode in ("n", "y"):
                reply = await session.call_tool("speak", _stamped(mode, worktree, env))
                assert not reply.is_error, reply.content
                seen.append((_speak_mode(main, env), _speak_mode(worktree, env)))
    assert seen == [("y", "n"), ("y", "y")]
