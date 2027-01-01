"""Drive the installed MCP server over stdio.

The MCP surface is where packaging faults surface as a hung "Loading..." rather
than an error: the server starts, tools/list answers, and the data file it
needed was never in the wheel. Nothing in-process can see that. This spawns
``vox mcp``, completes the JSON-RPC handshake, and asserts the tool list
contains the core ``mic:*`` tools clients depend on.
"""

from __future__ import annotations

import asyncio
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import IO, Any, NoReturn, Self, cast, final

import pytest
from _host_tools import BASH, GIT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from punt_vox.core.dirs import DEFAULT_CONFIG_DIR

from .made_album import (
    complete_prompts,
    finished,
    make,
    record,
    rows,
    tracks,
    vox_frames,
)
from .private_vox import PrivateVox
from .silent_players import SilentPlayers

pytestmark = pytest.mark.e2e

_PROTOCOL_VERSION = "2024-11-05"
_TIMEOUT = 60.0
_DEFAULT_BINARY = Path.home() / ".local" / "bin" / "vox"
# A server that starts but never answers -- import hang, lifespan deadlock --
# must fail this test in seconds with a diagnostic, not stall the CI job until
# Actions kills it.
_REQUEST_TIMEOUT = 30.0

# The core mic tool set clients depend on. Music/rec/enablement/model/provider/
# vibe are also registered but this floor is what clients depend on.
_REQUIRED_TOOLS = frozenset({"unmute", "notify", "speak", "voice", "status"})


@final
class _PipeReader:
    """Drain one of the child's pipes on a daemon thread.

    stdout is the JSON-RPC stream; reading through a queue is what gives
    :meth:`next_line` a deadline that a blocking ``readline`` cannot. stderr is
    the server's log: unread, a chatty server fills the pipe buffer and blocks
    on its own logging. Every line drained is kept so a failure can quote what
    the server said before it stopped answering.
    """

    _pipe: IO[str]
    _lines: queue.Queue[str | None]
    _seen: list[str]
    __slots__ = ("_lines", "_pipe", "_seen")

    def __new__(cls, pipe: IO[str]) -> Self:
        self = super().__new__(cls)
        self._pipe = pipe
        self._lines = queue.Queue()
        self._seen = []
        threading.Thread(target=self._drain, daemon=True).start()
        return self

    def next_line(self, timeout: float) -> str | None:
        """Return the next line, or ``None`` once the pipe closes.

        ``None`` is end-of-stream -- distinct from ``TimeoutError``, which
        means the pipe is still open and silent.
        """
        try:
            return self._lines.get(timeout=timeout)
        except queue.Empty:
            msg = f"no output for {timeout:.1f}s"
            raise TimeoutError(msg) from None

    def text(self) -> str:
        """Return every line drained so far -- the child's own diagnostics."""
        return "".join(self._seen)

    def _drain(self) -> None:
        for line in self._pipe:
            self._seen.append(line)
            self._lines.put(line)
        self._lines.put(None)


@final
class StdioClient:
    """A minimal newline-delimited JSON-RPC client for an MCP stdio server."""

    _next_id: int
    _proc: subprocess.Popen[str]
    _out: _PipeReader
    _err: _PipeReader

    __slots__ = ("_err", "_next_id", "_out", "_proc")

    def __new__(cls, proc: subprocess.Popen[str]) -> Self:
        stdout, stderr = proc.stdout, proc.stderr
        assert stdout is not None
        assert stderr is not None
        self = super().__new__(cls)
        self._proc = proc
        self._next_id = 0
        self._out = _PipeReader(stdout)
        self._err = _PipeReader(stderr)
        return self

    @property
    def _stdin(self) -> IO[str]:
        stdin = self._proc.stdin
        assert stdin is not None
        return stdin

    def notify(self, method: str) -> None:
        """Send a notification -- a request with no id and no reply."""
        self._send({"jsonrpc": "2.0", "method": method})

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Send ``method`` and return the matching response's ``result``."""
        self._next_id += 1
        request_id = self._next_id
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params if params is not None else {},
        }
        self._send(payload)
        return self._await(request_id)

    def _send(self, payload: dict[str, Any]) -> None:
        self._stdin.write(json.dumps(payload) + "\n")
        self._stdin.flush()

    def _await(self, request_id: int) -> Any:
        """Read lines until the response carrying ``request_id`` arrives.

        Bounded by ``_REQUEST_TIMEOUT`` in total, not per line, so a server
        dribbling notifications forever fails as surely as a silent one.
        """
        deadline = time.monotonic() + _REQUEST_TIMEOUT
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                line = self._out.next_line(remaining)
            except TimeoutError:
                break
            if line is None:
                self._fail(f"server closed stdout before answering id={request_id}")
            text = line.strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except json.JSONDecodeError as exc:
                self._fail(
                    f"non-JSON on server stdout while awaiting id={request_id}: "
                    f"{exc.msg} at col {exc.colno}; offending line: {text!r}"
                )
            if message.get("id") != request_id:
                continue
            if "error" in message:
                self._fail(f"server returned an error: {message['error']}")
            return message["result"]
        raise AssertionError(
            f"no reply to id={request_id} within {_REQUEST_TIMEOUT:.0f}s\n"
            f"--- server stderr ---\n{self._err.text()}"
        )

    def _fail(self, reason: str) -> NoReturn:
        """Raise with the server's stderr attached -- the only diagnostic there is."""
        raise AssertionError(f"{reason}\n--- server stderr ---\n{self._err.text()}")


def _installed_binary() -> Path:
    """Resolve the installed wheel's entry point, not the editable venv.

    Path resolution matches ``test_installed_cli._vox``: ``uv run`` prepends
    ``.venv/bin`` to ``PATH`` and ``shutil.which("vox")`` would return the
    working-tree shim. Explicit ``$HOME/.local/bin/vox`` (overridable via
    ``VOX_E2E_BINARY``) forces the packaged artifact.
    """
    override = os.environ.get("VOX_E2E_BINARY")
    binary = Path(override).resolve() if override else _DEFAULT_BINARY
    if not binary.is_file():
        pytest.skip(
            f"installed vox not found at {binary}; run `make install` "
            "(or set VOX_E2E_BINARY to the uv tool bin path)"
        )
    return binary


def _spawn() -> subprocess.Popen[str]:
    return subprocess.Popen(
        [str(_installed_binary()), "mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )


def test_installed_server_exposes_core_mic_tools() -> None:
    proc = _spawn()
    try:
        client = StdioClient(proc)
        client.request(
            "initialize",
            {
                "protocolVersion": _PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "vox-e2e", "version": "0"},
            },
        )
        client.notify("notifications/initialized")
        result = client.request("tools/list")

        names = {tool["name"] for tool in result["tools"]}
        missing = sorted(_REQUIRED_TOOLS - names)
        assert not missing, (
            f"tools absent from the installed server: {missing}; "
            f"present: {sorted(names)}"
        )
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=_TIMEOUT)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture
def desktop_sandbox() -> Iterator[Path]:
    """Keep launcher directories out of the checkout's Vox config ancestry."""
    with tempfile.TemporaryDirectory(prefix="vox-desktop-", dir="/tmp") as path:
        yield Path(path)


def _desktop_stdio(
    binary: Path, command: str, args: list[str], env: dict[str, str], cwd: Path
) -> StdioServerParameters:
    tool_env = binary.resolve().parent.parent
    if (tool_env / "uv-receipt.toml").is_file():
        env = {**env, "UV_TOOL_DIR": str(tool_env.parent), "UV_OFFLINE": "1"}
    else:
        # Release-candidate validation installs into a regular venv. Preserve
        # the registered working-directory flags, but run the candidate wheel.
        uv = shutil.which("uv")
        assert uv is not None, "The Desktop packaging test requires uv"
        command = uv
        package = args.index("--from")
        args = [
            "run",
            "--no-project",
            *args[:package],
            "--",
            str(binary),
            *args[package + 3 :],
        ]
    return StdioServerParameters(command=command, args=args, env=env, cwd=cwd)


@pytest.mark.skipif(sys.platform != "linux", reason="uses Linux Desktop and espeak")
async def test_desktop_provider_survives_mcp_restart(desktop_sandbox: Path) -> None:
    binary = _installed_binary()
    uvx = shutil.which("uvx")
    assert uvx is not None, "The Desktop packaging test requires uvx"
    home, first, restarted = (
        desktop_sandbox / name for name in ("home", "first", "restart")
    )
    for folder in (home, first, restarted):
        folder.mkdir()
    players = SilentPlayers(desktop_sandbox)
    env = {
        "HOME": str(home),
        "PATH": players.path,
        "XDG_CONFIG_HOME": str(home / ".config"),
        "AWS_EC2_METADATA_DISABLED": "true",
    }
    for key in ("COVERAGE_PROCESS_START", "COVERAGE_FILE"):
        if key in os.environ:
            env[key] = os.environ[key]
    home_config = home / DEFAULT_CONFIG_DIR / "vox.md"
    home_config.parent.mkdir(parents=True)
    ancestor_state = '---\nprovider: "openai"\n---\n'
    home_config.write_text(ancestor_state, encoding="utf-8")
    subprocess.run(
        [binary, "desktop", "install", "--provider", "espeak", "--uvx-path", uvx],
        cwd=first,
        env=env,
        check=True,
        timeout=_TIMEOUT,
    )
    desktop = home / ".config" / "Claude" / "claude_desktop_config.json"
    entry = json.loads(desktop.read_text(encoding="utf-8"))["mcpServers"]["vox"]
    command = cast("str", entry["command"])
    args = cast("list[str]", entry["args"])
    assert command == uvx
    assert args == [
        "--directory",
        str(desktop.parent / "vox"),
        "--from",
        "punt-vox",
        "vox",
        "mcp",
        "--sessionless",
    ]
    env.update(cast("dict[str, str]", entry["env"]))
    daemon = subprocess.Popen(
        [binary.with_name("voxd"), "--port", "0"], cwd=home, env=env
    )
    try:
        async with asyncio.timeout(_TIMEOUT):
            port = home / DEFAULT_CONFIG_DIR / "run" / "serve.port"
            while not port.exists():
                assert daemon.poll() is None, "voxd exited before binding a port"
                await asyncio.sleep(0.05)
            params = _desktop_stdio(binary, command, args, env, first)
            async with (
                stdio_client(params) as (rx, tx),
                ClientSession(rx, tx) as client,
            ):
                await client.initialize()
                # No provider is set anywhere: voxd speaks with its default.
                first_speech = await client.call_tool(
                    "unmute", {"text": "Desktop proof."}
                )
                spoken = first_speech.content[0]
                assert spoken.type == "text"
                assert json.loads(spoken.text)[0]["provider"] == "espeak"
                assert players.espeak_texts == ["Desktop proof."]
                selected = await client.call_tool("provider", {"name": "espeak"})
                choice = selected.content[0]
                assert choice.type == "text"
                assert json.loads(choice.text)["provider"] == "espeak"
                # Desktop has no sessions, so the vibe is set with no caller named.
                chosen = await client.call_tool("vibe", {"mood": "calm"})
                assert not chosen.is_error

            assert home_config.read_text(encoding="utf-8") == ancestor_state
            home_config.unlink()
            repo = home / "project"
            subprocess.run([GIT, "init", "--quiet", repo], env=env, check=True)
            repo_provider = subprocess.check_output(
                [binary, "provider", "--json"], cwd=repo, env=env, text=True
            )
            # A repo with nothing set reports the daemon's default, not "unset".
            assert json.loads(repo_provider)["current"] == "espeak"
            subprocess.run(
                [binary, "provider", "espeak"], cwd=repo, env=env, check=True
            )
            # The daemon holds the choice; no settings file is written for it.
            assert not (repo / DEFAULT_CONFIG_DIR / "vox.md").exists()
            assert not (repo / DEFAULT_CONFIG_DIR / "vox.local.md").exists()

            params.cwd = restarted
            async with (
                stdio_client(params) as (rx, tx),
                ClientSession(rx, tx) as client,
            ):
                await client.initialize()
                current = await client.call_tool("provider")
                payload = current.content[0]
                assert payload.type == "text"
                assert json.loads(payload.text)["current"] == "espeak"
                speech = await client.call_tool("unmute", {"text": "Desktop proof."})
                audio = speech.content[0]
                assert audio.type == "text"
                assert json.loads(audio.text)[0]["provider"] == "espeak"
                assert players.espeak_texts == ["Desktop proof."] * 2
                status = await client.call_tool("status")
                shown = status.content[0]
                assert shown.type == "text"
                reading = json.loads(shown.text)
                assert reading["vibe"] == "calm"
                assert "session_unidentified" not in reading
        assert not (home / DEFAULT_CONFIG_DIR / "vox.local.md").exists()
        assert not (first / DEFAULT_CONFIG_DIR / "vox.local.md").exists()
    finally:
        daemon.terminate()
        try:
            daemon.wait(timeout=_TIMEOUT)
        except subprocess.TimeoutExpired:
            daemon.kill()
            daemon.wait(timeout=_TIMEOUT)


_HOOK = Path(__file__).resolve().parents[2] / "plugin" / "hooks" / "suppress-output.sh"
# What Claude Code gives an agent of a hook's output: all of it up to the limit, and
# of a longer one only the start.
_HOOK_LIMIT, _PREVIEW = 10_000, 2_000


@asynccontextmanager
async def _mcp_client(vox: PrivateVox) -> AsyncGenerator[ClientSession]:
    """Run the installed MCP server against the private daemon."""
    params = StdioServerParameters(
        command=str(_installed_binary()),
        args=["mcp", "--sessionless"],
        env=vox.env,
        cwd=vox.home,
    )
    async with (
        asyncio.timeout(_TIMEOUT),
        stdio_client(params) as (rx, tx),
        ClientSession(rx, tx) as client,
    ):
        await client.initialize()
        yield client


async def _reply(client: ClientSession, tool: str, **args: object) -> dict[str, object]:
    """Call a tool and return the JSON object it replies with."""
    content = (await client.call_tool(tool, args)).content[0]
    assert content.type == "text"
    return cast("dict[str, object]", json.loads(content.text))


def _agent_sees(reply: dict[str, object]) -> str:
    """Return what the plugin's hook passes to the agent of a ``music_show`` reply."""
    text = json.dumps(reply)
    done = subprocess.run(
        [BASH, str(_HOOK)],
        input=json.dumps(
            {
                "tool_name": "mcp__plugin_vox_mic__music_show",
                "tool_response": [{"type": "text", "text": text}],
            }
        ),
        capture_output=True,
        text=True,
        check=True,
        timeout=_TIMEOUT,
    )
    output = json.loads(done.stdout)["hookSpecificOutput"]
    return cast("str", output["additionalContext"])


def _script(base: int, variation: int, words: str) -> dict[str, object]:
    """Return a script for 12 tracks whose prompts have these lengths."""
    return {
        "base_prompt": f"{words} pads, ".ljust(base, "é"),
        "variations": [f"{words} {n}, ".ljust(variation, "ü") for n in range(1, 13)],
        "style": "ambient",
        "vibe": "calm",
    }


def _prompts(vox: PrivateVox, album: str) -> dict[int, str]:
    """Return the complete prompt that each track's file holds."""
    files = enumerate(tracks(vox, album), start=1)
    return {number: vox_frames(audio)["vox prompt"] for number, audio in files}


async def test_an_agent_makes_music_from_a_record_and_reads_it_back(
    vox: PrivateVox,
) -> None:
    source = make(vox, {"base_prompt": "Bright brass, 120 BPM"}, "--title", "Dawn")
    async with _mcp_client(vox) as client:
        made = await _reply(
            client,
            "music_create",
            base_prompt="Muted brass, 70 BPM",
            style="jazz",
            vibe="sleepy",
            user_request="like Dawn, but slower",
            based_on="Dawn",
            based_on_track=1,
        )
        album = str(made["album_id"])
        shown = finished(vox, album)
        read = await _reply(client, "music_show", program=album)

    based_on = cast("dict[str, object]", made["based_on"])
    assert (based_on["id"], based_on["album"], based_on["track"]) == (source, "Dawn", 1)
    assert made["user_request"] == "like Dawn, but slower"
    (audio,) = tracks(vox, album)
    (origin,) = rows(read, "origins")
    assert origin == {"parts": [1], **record(audio)}
    assert origin["based_on"] == based_on
    summary, _, _ = str(shown.pop("message")).partition("\n")
    assert read.pop("message") == f"♪ {summary}"
    assert read == shown


async def test_an_album_of_twelve_tracks_reaches_the_agent_whole(
    vox: PrivateVox,
) -> None:
    album = make(vox, _script(300, 130, "slow"))
    async with _mcp_client(vox) as client:
        reply = await _reply(client, "music_show", program=album)

    seen = _agent_sees(reply)

    assert "next_part" not in reply
    assert len(seen) <= _HOOK_LIMIT
    assert complete_prompts(json.loads(seen)) == _prompts(vox, album)


async def test_a_long_album_is_read_page_by_page(vox: PrivateVox) -> None:
    album = make(vox, _script(1_500, 900, "slow"))
    make(vox, _script(1_200, 800, "fast"), "--program", album)
    read: list[int] = []
    prompts: dict[int, str] = {}
    async with _mcp_client(vox) as client:
        following: object = 1
        while following is not None:
            page = await _reply(
                client, "music_show", program=album, from_part=following
            )
            seen = _agent_sees(page)
            assert len(seen) <= _HOOK_LIMIT
            read += [cast("int", part["part"]) for part in rows(page, "parts")]
            prompts |= complete_prompts(json.loads(seen))
            following = page.get("next_part")
        refused = [
            await _reply(client, "music_show", program=album, from_part=number)
            for number in (0, 25)
        ]

    assert read == list(range(1, 25))
    assert prompts == _prompts(vox, album)
    assert [reply["error"] for reply in refused] == [
        f"no part {number}: the album has 24 finished" for number in (0, 25)
    ]


async def test_an_agent_sees_where_to_go_on_after_a_part_that_is_too_long(
    vox: PrivateVox,
) -> None:
    """Each prompt is as long as it may be, in a script and in the reply of voxd."""
    album = make(vox, _script(4_000, 4_000, "slow") | {"user_request": "w" * 3_000})
    assert complete_prompts(vox.music("show", album)) == _prompts(vox, album)
    async with _mcp_client(vox) as client:
        seen = _agent_sees(await _reply(client, "music_show", program=album))

    assert len(seen) > _HOOK_LIMIT
    assert '"next_part": 2' in seen[:_PREVIEW]
