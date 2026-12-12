"""Verify ``MicCallGate`` through a real MCP client session against the mic server.

Every call here goes over the in-memory MCP transport, so the server's own
checks (input validation, output schema) run as they do for Claude Code.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, NoReturn

import pytest
from fastmcp import Client, FastMCP
from mcp_types import TextContent

from punt_vox import logging_config, paths
from punt_vox.config import ConfigStore
from punt_vox.server import mcp
from punt_vox.server_call_gate import MicCallGate

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from mcp_types import CallToolResult

pytestmark = pytest.mark.asyncio


async def _call(name: str, arguments: dict[str, object]) -> CallToolResult:
    """Return the raw MCP result of calling mic:*name* with *arguments*."""
    async with Client(mcp) as client:
        # ``Client`` infers its transport from the server it is given, and that
        # inference leaves the reply untyped; the method itself returns this.
        result: CallToolResult = await client.call_tool_mcp(name, arguments)
    return result


def _text(result: CallToolResult) -> str:
    """Return the single text block of *result*."""
    [block] = result.content
    assert isinstance(block, TextContent)
    return block.text


@pytest.fixture
def dormant_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run the server from a git repository where vox was never enabled."""
    (tmp_path / ".git").mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.usefixtures("dormant_repo")
async def test_dormant_tool_replies_with_the_enable_hint() -> None:
    result = await _call("voice", {})
    payload = json.loads(_text(result))
    assert (payload["enabled"], payload["status"]) == (False, "absent")


@pytest.mark.usefixtures("dormant_repo")
async def test_dormant_reply_satisfies_the_tools_output_schema() -> None:
    result = await _call("speak", {"mode": "y"})
    assert not result.is_error, result.content


@pytest.mark.usefixtures("dormant_repo")
async def test_dormant_reply_carries_the_text_as_structured_content() -> None:
    result = await _call("speak", {"mode": "y"})
    assert result.structured_content == {"result": _text(result)}


@pytest.mark.usefixtures("dormant_repo")
async def test_enablement_stays_live_while_dormant() -> None:
    result = await _call("enablement", {"action": "enable", "scope": "bogus"})
    assert "vox enable" not in _text(result)


async def test_unknown_argument_is_an_error_result() -> None:
    result = await _call("speak", {"mode": "y", "voice": "benno"})
    assert result.is_error


async def test_unknown_argument_error_names_tool_and_arguments() -> None:
    result = await _call("notify", {"mode": "y", "zeta": 1, "alpha": 2})
    assert _text(result) == "unexpected argument(s) for mic:notify: alpha, zeta"


async def test_unknown_tool_is_left_to_the_server() -> None:
    result = await _call("nope", {})
    assert _text(result) == "Unknown tool: 'nope'"


async def test_declared_arguments_reach_the_tool() -> None:
    result = await _call("speak", {"mode": "invalid"})
    assert "error" in json.loads(_text(result))


def _boom() -> NoReturn:
    """Fail the way a tool with a bug does."""
    msg = "kaboom"
    raise RuntimeError(msg)


@pytest.fixture
def vox_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Configure the MCP client's logging, outside any repository, and yield vox.log."""
    root, fastmcp_logger = logging.getLogger(), logging.getLogger("fastmcp")
    saved = (root.handlers[:], root.level, fastmcp_logger.handlers[:])
    propagate = fastmcp_logger.propagate
    monkeypatch.setattr(
        ConfigStore, "resolve_log_level", classmethod(lambda cls: "info")
    )
    monkeypatch.chdir(tmp_path)
    logging_config.configure_client_logging(role="mcp")
    yield paths.log_dir() / "vox.log"
    for handler in root.handlers:
        handler.close()
    root.handlers[:], fastmcp_logger.handlers[:] = saved[0], saved[2]
    root.setLevel(saved[1])
    fastmcp_logger.propagate = propagate


async def test_a_raising_tool_leaves_its_traceback_in_vox_log(vox_log: Path) -> None:
    server = FastMCP("gated", middleware=[MicCallGate()])
    server.tool(_boom, name="boom")
    async with Client(server) as client:
        await client.call_tool_mcp("boom", {})
    contents = vox_log.read_text()
    assert "mic:boom failed" in contents
    assert "RuntimeError: kaboom" in contents


async def test_an_argument_refusal_leaves_a_warning_in_vox_log(vox_log: Path) -> None:
    await _call("speak", {"mode": "y", "voice": "benno"})
    lines = [
        line for line in vox_log.read_text().splitlines() if "mic:speak refused" in line
    ]
    assert len(lines) == 1, vox_log.read_text()
    assert "[WARNING]" in lines[0]
    assert "unexpected argument(s) for mic:speak: voice" in lines[0]


async def test_a_refusal_logs_no_traceback(vox_log: Path) -> None:
    await _call("speak", {"mode": "y", "voice": "benno"})
    assert "Traceback" not in vox_log.read_text()


async def test_an_invalid_argument_value_is_logged_as_a_refusal(vox_log: Path) -> None:
    await _call("notify", {"mode": "n"})
    refused = [
        line
        for line in vox_log.read_text().splitlines()
        if "mic:notify refused" in line
    ]
    assert len(refused) == 1, vox_log.read_text()
