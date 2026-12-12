"""Verify ``MicCallGate`` through a real MCP client session against the mic server.

Every call here goes over the in-memory MCP transport, so the server's own
checks (input validation, output schema) run as they do for Claude Code.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client
from mcp_types import TextContent

from punt_vox.server import mcp

if TYPE_CHECKING:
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
