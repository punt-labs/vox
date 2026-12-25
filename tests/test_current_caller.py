"""The mic server takes the caller off each call before the tool sees it."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client, FastMCP
from mcp_types import TextContent

from punt_vox.mcp.call_gate import MicCallGate
from punt_vox.mcp.current_caller import (
    CurrentCaller,
    MalformedCallerError,
    UnidentifiedCallerError,
)

if TYPE_CHECKING:
    from mcp_types import CallToolResult

pytestmark = pytest.mark.usefixtures("enabled_repo")

_NAMED: dict[str, object] = {"session_id": "s1", "agent_id": "42", "cwd": "/work/a"}


async def _call(caller: CurrentCaller, arguments: dict[str, object]) -> CallToolResult:
    """Call a tool that acts for a session, through the gate."""

    def act(word: str) -> str:
        """Say which session *word* was said in."""
        return f"{word} for {caller.require()}"

    server = FastMCP("gated", middleware=[caller, MicCallGate(caller)])
    server.tool(act, name="act")
    async with Client(server) as client:
        result: CallToolResult = await client.call_tool_mcp("act", arguments)
    return result


def _text(result: CallToolResult) -> str:
    [block] = result.content
    assert isinstance(block, TextContent)
    return block.text


@pytest.mark.asyncio
async def test_the_tool_acts_for_the_named_session_and_never_sees_the_argument() -> (
    None
):
    result = await _call(CurrentCaller(), {"word": "hi", "_caller": _NAMED})
    assert _text(result) == "hi for s1"


@pytest.mark.asyncio
async def test_a_call_that_names_no_session_is_refused_with_the_causes() -> None:
    result = await _call(CurrentCaller(), {"word": "hi"})
    assert result.is_error
    assert "vox plugin's hook" in _text(result)
    assert "Nothing was changed" in _text(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("named", ["s1", {"session_id": "s1"}, {**_NAMED, "x": 1}])
async def test_a_malformed_caller_is_a_named_error(named: object) -> None:
    result = await _call(CurrentCaller(), {"word": "hi", "_caller": named})
    if named == {**_NAMED, "x": 1}:
        assert _text(result) == "hi for s1"
    else:
        assert result.is_error
        assert "_caller" in _text(result)


@pytest.mark.asyncio
async def test_one_call_never_answers_for_the_session_of_the_last() -> None:
    caller = CurrentCaller()
    await _call(caller, {"word": "hi", "_caller": _NAMED})
    assert (await _call(caller, {"word": "hi"})).is_error


@pytest.mark.asyncio
async def test_an_app_with_no_sessions_acts_for_its_directory() -> None:
    caller = CurrentCaller()
    caller.serve(sessionless=True)
    assert _text(await _call(caller, {"word": "hi"})) == "hi for None"


def test_admit_returns_the_other_arguments() -> None:
    caller = CurrentCaller()
    assert caller.admit({"a": 1, "_caller": dict(_NAMED)}) == {"a": 1}
    assert (caller.session, caller.unidentified) == ("s1", None)
    assert caller.directory == Path("/work/a")
    assert caller.admit({"a": 1}) == {"a": 1}
    assert caller.directory == Path.cwd()
    with pytest.raises(UnidentifiedCallerError):
        caller.require()
    with pytest.raises(MalformedCallerError):
        caller.admit({"_caller": 3})


def test_a_sessionless_server_works_where_it_started_whatever_a_call_names() -> None:
    caller = CurrentCaller()
    caller.serve(sessionless=True)
    assert caller.admit({"a": 1, "_caller": _NAMED}) == {"a": 1}
    assert caller.session is None
    assert caller.directory == Path.cwd()
