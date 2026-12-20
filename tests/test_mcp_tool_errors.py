"""Pin the validation error a malformed ``unmute`` or ``rec`` call returns.

The error is what an agent reads to correct its call, so it must name the tool
it called and describe a missing argument the way a plain tool function does.
"""

from __future__ import annotations

import pytest
from fastmcp import Client

import punt_vox.mcp.server as srv


async def _error_text(name: str, arguments: dict[str, object]) -> str:
    """Return the text of the error reply to one malformed call."""
    async with Client(srv.mcp) as client:
        reply = await client.call_tool(name, arguments, raise_on_error=False)
    assert reply.is_error
    return " | ".join(getattr(part, "text", "") for part in reply.content)


@pytest.mark.asyncio
async def test_bad_unmute_argument_error_names_the_unmute_tool() -> None:
    text = await _error_text("unmute", {"rate": "fast"})
    assert "call[unmute]" in text


@pytest.mark.asyncio
async def test_missing_rec_subcommand_error_names_the_rec_tool() -> None:
    text = await _error_text("rec", {})
    assert "call[rec]" in text


@pytest.mark.asyncio
async def test_missing_rec_subcommand_reports_a_missing_argument() -> None:
    text = await _error_text("rec", {})
    assert "type=missing_argument" in text
    assert "Missing required argument" in text
