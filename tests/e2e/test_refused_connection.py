"""What the installed command and MCP server say when voxd refuses to let them in.

The daemon is up, and the caller has a wrong token, so voxd answers the WebSocket
handshake with HTTP 403. That is not the socket error of a daemon that is down.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import cast

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .private_vox import PrivateVox
from .test_installed_mcp import _installed_binary

pytestmark = pytest.mark.e2e

_WRONG = "a-token-that-voxd-never-gave-out"
_INTRUDER = {"VOXD_TOKEN": _WRONG}  # Used instead of the token file.


@pytest.fixture(scope="module")
def vox() -> Iterator[PrivateVox]:
    """Run one daemon for the file."""
    with PrivateVox.temporary(_installed_binary()) as private:
        private.start()
        yield private


def _refusal(vox: PrivateVox) -> str:
    """Return the message for a handshake that voxd answered with HTTP 403."""
    return (
        f"Cannot connect to voxd at ws://127.0.0.1:{vox.port}/ws: "
        "server rejected WebSocket connection: HTTP 403"
    )


@pytest.mark.skipif(sys.platform != "linux", reason="reads the text espeak was given")
def test_a_command_with_the_right_token_reaches_the_player() -> None:
    """Show that a call is noted, so that no calls below means nothing was played."""
    with PrivateVox.temporary(_installed_binary()) as private:
        private.start()
        done = private.command("say", "hello")

        assert done.returncode == 0, done
        assert private.espeak_texts == ["hello"]


@pytest.mark.parametrize("words", [("music", "status"), ("say", "hello")])
def test_a_refused_command_ends_with_one_clean_error(
    vox: PrivateVox, words: tuple[str, ...]
) -> None:
    done = vox.command(*words, extra=_INTRUDER)

    assert vox.player_calls == []
    assert (done.returncode, done.stdout) == (1, ""), done
    # A warning from the log may come first: say asks for the settings, then speaks.
    assert done.stderr.splitlines()[-1] == f"Error: {_refusal(vox)}"
    assert "Traceback" not in done.stderr
    assert _WRONG not in done.stderr


@pytest.mark.parametrize("words", [("music", "status"), ("say", "hello")])
def test_a_refused_command_answers_json_with_the_same_error(
    vox: PrivateVox, words: tuple[str, ...]
) -> None:
    done = vox.command(*words, "--json", extra=_INTRUDER)

    assert vox.player_calls == []
    assert done.returncode == 1, done
    assert json.loads(done.stdout) == {"error": _refusal(vox)}
    assert "Traceback" not in done.stderr
    assert _WRONG not in done.stdout + done.stderr


def test_the_refusal_is_from_voxd_and_the_settings_read_survives_it(
    vox: PrivateVox,
) -> None:
    before = len(vox.log())

    vox.command("say", "hello", extra=_INTRUDER)

    assert vox.player_calls == []
    log = vox.log()[before:]
    # say asks twice: for the settings, which it can do without, and to speak.
    assert log.count("Auth rejected: connection from") == 2, log
    assert "cli.shell_settings: settings unavailable: Cannot connect" in log
    assert _WRONG not in log


async def _answer(
    vox: PrivateVox, tool: str, arguments: Mapping[str, object], errors: Path
) -> dict[str, object]:
    """Return the JSON that ``tool`` of a refused MCP server answers with."""
    server = StdioServerParameters(
        command=str(_installed_binary()),
        args=["mcp", "--sessionless"],
        env=vox.env | _INTRUDER,
        cwd=vox.home,
    )
    with errors.open("w") as errlog:
        async with (
            stdio_client(server, errlog=errlog) as (rx, tx),
            ClientSession(rx, tx) as client,
        ):
            await client.initialize()
            reply = await client.call_tool(tool, dict(arguments))
    assert vox.player_calls == []
    assert not reply.is_error, reply
    assert _WRONG not in str(reply) + errors.read_text() + vox.log()
    content = reply.content[0]
    assert content.type == "text"
    return cast("dict[str, object]", json.loads(content.text))


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("music_status", {}),
        ("rec", {"subcommand": "list"}),
        ("unmute", {"text": "hello"}),
    ],
)
async def test_a_refused_tool_answers_with_its_error_reply(
    vox: PrivateVox, tmp_path: Path, tool: str, arguments: dict[str, object]
) -> None:
    reply = await _answer(vox, tool, arguments, tmp_path / "stderr")

    assert reply == {"error": _refusal(vox)}


async def test_a_refused_vibe_is_kept_and_the_reply_says_why(
    vox: PrivateVox, tmp_path: Path
) -> None:
    reply = await _answer(vox, "vibe", {"mood": "calm"}, tmp_path / "stderr")

    kept = f"{_refusal(vox)}. Your change is kept and retried until voxd takes it."
    assert reply == {"vibe": {}, "warning": kept}


async def test_the_refused_status_tool_still_answers_and_says_why(
    vox: PrivateVox, tmp_path: Path
) -> None:
    reply = await _answer(vox, "status", {}, tmp_path / "stderr")

    assert reply["provider_status"] == {
        "name": "",
        "ready": False,
        "reason": "voxd_unavailable",
        "detail": _refusal(vox),
    }
    settings = [reply[name] for name in ("notify", "speak", "vibe_mode")]
    assert settings == ["unknown"] * 3
    assert reply["program"] == {"error": _refusal(vox)}
