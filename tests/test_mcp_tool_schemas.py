"""Pin the ``tools/list`` entries of the ``unmute``, ``rec``, ``vibe`` and music tools.

FastMCP builds each tool's input schema from the registered function's
signature and docstring. Restructuring the code behind a tool (an args object,
a moved module) must not change what a calling agent reads, so the description
and input schema each tool serves over the real MCP protocol are compared,
whole, against the copy recorded in ``fixtures/mic_tool_schemas.json``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastmcp import Client

import punt_vox.mcp.server as srv
from punt_vox.core.usage import McpTool

_PINNED = Path(__file__).parent / "fixtures" / "mic_tool_schemas.json"
_TOOLS = ("unmute", "rec", "vibe", *(t for t in McpTool if t.startswith("music_")))


async def _served() -> dict[str, dict[str, object]]:
    """Return each pinned tool's description and input schema as served."""
    async with Client(srv.mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
    return {
        name: {
            "description": tools[name].description,
            "inputSchema": tools[name].input_schema,
        }
        for name in _TOOLS
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("name", _TOOLS)
async def test_mcp_tool_schema_matches_pin(name: str) -> None:
    """The served description and input schema equal the pinned copy."""
    pinned = json.loads(_PINNED.read_text(encoding="utf-8"))
    served = await _served()
    assert json.loads(json.dumps(served[name])) == pinned[name]


@pytest.mark.asyncio
async def test_the_server_registers_exactly_the_tools_the_registry_names() -> None:
    async with Client(srv.mcp) as client:
        served = {tool.name for tool in await client.list_tools()}
    assert served == set(McpTool)
