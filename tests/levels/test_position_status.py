"""What a person and an agent read of the position, from a real voxd and mpv.

voxd, the ``vox`` command and the MCP server are the real programs, in a home of
their own. mpv is real too, but plays to the null audio device.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from mcp import ClientSession
from mcp.client.stdio import stdio_client
from programs.conftest import seed_album
from test_voice_selection_mcp_subprocess import (
    _call,
    mcp_server,
    vox_command,
    vox_repo,
)
from test_voice_selection_subprocess import espeak_env, running_voxd

from levels import meter

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

pytestmark = pytest.mark.levels

logger = logging.getLogger(__name__)

_ALBUM = "a3f1c9"
_PLAYING = r"playing 1 of 2, 0:\d\d of 0:30"
_PAUSED = r"paused 1 of 2, 0:\d\d of 0:30"


@pytest.fixture
def silent_env(tmp_path: Path) -> Iterator[dict[str, str]]:
    """Yield an environment whose mpv is silent, in a home short enough for a socket."""
    meter.require("mpv")
    env = espeak_env(tmp_path)
    mpv = tmp_path / "silent" / "mpv"
    mpv.parent.mkdir()
    mpv.write_text(f'#!/bin/sh\nexec {shutil.which("mpv")} "$@" --ao=null\n')
    mpv.chmod(0o755)
    with tempfile.TemporaryDirectory(prefix="vox-", dir="/tmp") as home:
        album = Path(home, "Music", "vox")
        locator = seed_album(album, 1, 2, album_id=_ALBUM)
        for track in (album / locator).rglob("*.mp3"):
            meter.tone(track, 30.0, -12)
        yield {**env, "HOME": home, "PATH": f"{mpv.parent}:{env['PATH']}"}


def _vox(env: Mapping[str, str], *args: str) -> str:
    command = [str(vox_command()), *args]
    done = subprocess.run(
        command, env=dict(env), check=True, capture_output=True, text=True, timeout=60
    )
    return done.stdout


def _status_line(env: Mapping[str, str], wanted: str) -> str:
    """Return the headline of the status once it reads as *wanted*."""
    deadline = time.monotonic() + 30
    line = _vox(env, "music", "status")
    while not re.search(wanted, line) and time.monotonic() < deadline:
        time.sleep(0.2)
        line = _vox(env, "music", "status")
    if re.search(wanted, line):
        return line.splitlines()[0]
    pytest.fail(f"never read {wanted!r}; last: {line!r}")


async def test_the_command_and_the_tools_say_where_in_the_track_playback_is(
    silent_env: dict[str, str], tmp_path: Path
) -> None:
    repo = vox_repo(tmp_path, "repo", silent_env)
    with running_voxd(silent_env):
        assert (
            "position"
            not in json.loads(_vox(silent_env, "--json", "music", "status"))["program"]
        )

        _vox(silent_env, "music", "play", _ALBUM)
        logger.info(_status_line(silent_env, _PLAYING))
        _vox(silent_env, "music", "pause")
        logger.info(_status_line(silent_env, _PAUSED))

        record = json.loads(_vox(silent_env, "--json", "music", "status"))
        position = record["program"]["position"]
        assert re.search(_PAUSED, record["message"])
        assert position["advancing"] is False
        assert 0 < position["elapsed_ms"] < 30_000
        assert abs(position["duration_ms"] - 30_000) < 100

        async with (
            stdio_client(mcp_server(silent_env, repo)) as (rx, tx),
            ClientSession(rx, tx) as session,
        ):
            await session.initialize()
            music = await _call(session, "music", {"subcommand": "status"})
            assert re.search(_PAUSED, str(music["message"]))
            status = await _call(session, "status")
            for reply in (music, status):
                program = cast("dict[str, object]", reply["program"])
                assert program["position"] == position

        _vox(silent_env, "music", "stop")
        assert _status_line(silent_env, "Nothing playing") == "Nothing playing."


async def test_an_album_ends_after_its_last_track_and_plays_again_from_the_first(
    silent_env: dict[str, str], tmp_path: Path
) -> None:
    repo = vox_repo(tmp_path, "repo", silent_env)
    second = next(Path(silent_env["HOME"], "Music", "vox").rglob("002.mp3"))
    meter.tone(second, 3.0, -12)
    with running_voxd(silent_env):
        _vox(silent_env, "music", "play", _ALBUM, "--part", "2")
        logger.info(_status_line(silent_env, r"playing 2 of 2, 0:0\d of 0:03"))
        logger.info(_status_line(silent_env, "Nothing playing"))
        _vox(silent_env, "music", "play")
        logger.info(_status_line(silent_env, _PLAYING))

        async with (
            stdio_client(mcp_server(silent_env, repo)) as (rx, tx),
            ClientSession(rx, tx) as session,
        ):
            await session.initialize()
            ask: dict[str, object] = {"subcommand": "play", "album_id": _ALBUM}
            chosen = await _call(session, "music", {**ask, "part": 2})
            assert "error" not in chosen
            assert "playing 2 of 2" in _vox(silent_env, "music", "status")
            _status_line(silent_env, "Nothing playing")
            refusal = await _call(session, "music", {**ask, "part": 3})
            assert "cannot play track 3" in str(refusal["error"])

        assert "Nothing playing" in _vox(silent_env, "music", "status")
        _vox(silent_env, "music", "stop")


async def test_the_command_and_the_tool_say_that_a_skip_moved_nothing(
    silent_env: dict[str, str], tmp_path: Path
) -> None:
    repo = vox_repo(tmp_path, "repo", silent_env)
    Path(str(shutil.which("mpv", path=silent_env["PATH"]))).write_text(
        "#!/bin/sh\nexit 1\n"
    )
    refusal = "The audio player is not ready; nothing moved."
    with running_voxd(silent_env):
        _vox(silent_env, "music", "play", _ALBUM)
        assert _vox(silent_env, "music", "forward").strip() == refusal
        async with (
            stdio_client(mcp_server(silent_env, repo)) as (rx, tx),
            ClientSession(rx, tx) as session,
        ):
            await session.initialize()
            reply = await _call(session, "music", {"subcommand": "back"})
        assert reply["applied"] is False
        assert reply["message"] == f"♪ {refusal}"
