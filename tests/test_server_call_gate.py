"""Verify ``MicCallGate`` through a real MCP client session against the mic server.

Every call here goes over the in-memory MCP transport, so the server's own
checks (input validation, output schema) run as they do for Claude Code.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import threading
from logging.handlers import BufferingHandler
from typing import TYPE_CHECKING, NoReturn

import pytest
from fastmcp import Client, FastMCP
from mcp import MCPError
from mcp_types import TextContent

from punt_vox.core import logging_config, paths
from punt_vox.core.config import ConfigStore
from punt_vox.mcp.call_gate import MicCallGate
from punt_vox.mcp.current_caller import CurrentCaller
from punt_vox.mcp.enablement import EnablementTool
from punt_vox.mcp.server import mcp

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from mcp_types import CallToolResult

# Every test runs in a repository where vox is on; one that wants it off says so
# through ``dormant_repo``.
pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("enabled_repo")]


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
def dormant_repo(enabled_repo: Path) -> Path:
    """Run the server from a git repository where vox was never enabled."""
    shutil.rmtree(enabled_repo / ".punt-labs")
    return enabled_repo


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


# The fastmcp loggers whose filters vox logging may change.
_FASTMCP_LOGGERS = ("fastmcp.server.mixins.mcp_operations", "fastmcp.server.server")


@pytest.fixture
def vox_level() -> str:
    """Return the level vox logging is configured at; a test may override it."""
    return "info"


@pytest.fixture
def vox_log(
    enabled_repo: Path, monkeypatch: pytest.MonkeyPatch, vox_level: str
) -> Iterator[Path]:
    """Configure the MCP client's logging in the enabled repo and yield vox.log."""
    root, fastmcp_logger = logging.getLogger(), logging.getLogger("fastmcp")
    saved = (root.handlers[:], root.level, fastmcp_logger.handlers[:])
    propagate, fastmcp_level = fastmcp_logger.propagate, fastmcp_logger.level
    filters = {name: logging.getLogger(name).filters[:] for name in _FASTMCP_LOGGERS}
    monkeypatch.setattr(
        ConfigStore, "resolve_log_level", classmethod(lambda cls: vox_level)
    )
    monkeypatch.chdir(enabled_repo)
    logging_config.configure_client_logging(role="mcp")
    yield paths.log_dir() / "vox.log"
    for handler in root.handlers:
        handler.close()
    root.handlers[:], fastmcp_logger.handlers[:] = saved[0], saved[2]
    root.setLevel(saved[1])
    fastmcp_logger.propagate = propagate
    fastmcp_logger.setLevel(fastmcp_level)
    for name, kept in filters.items():
        logging.getLogger(name).filters[:] = kept


def _warnings(log: Path) -> list[str]:
    return [line for line in log.read_text().splitlines() if "[WARNING]" in line]


async def test_a_raising_tool_leaves_one_traceback_in_vox_log(vox_log: Path) -> None:
    server = FastMCP("gated", middleware=[MicCallGate(CurrentCaller())])
    server.tool(_boom, name="boom")
    async with Client(server) as client:
        await client.call_tool_mcp("boom", {})
    contents = vox_log.read_text()
    assert contents.count("Traceback (most recent call last)") == 1, contents
    assert "RuntimeError: kaboom" in contents


async def test_a_raising_tool_leaves_its_reason_once(vox_log: Path) -> None:
    server = FastMCP("gated", middleware=[MicCallGate(CurrentCaller())])
    server.tool(_boom, name="boom")
    async with Client(server) as client:
        await client.call_tool_mcp("boom", {})
    contents = vox_log.read_text()
    assert contents.count(": kaboom") == 1, contents


def _not_a_number() -> float:
    """Return a value JSON cannot carry, which fastmcp refuses after the tool ran."""
    return float("nan")


async def _call_not_a_number() -> CallToolResult:
    server = FastMCP("gated", middleware=[MicCallGate(CurrentCaller())])
    server.tool(_not_a_number, name="nan")
    async with Client(server) as client:
        result: CallToolResult = await client.call_tool_mcp("nan", {})
    return result


async def test_a_result_fastmcp_refuses_leaves_its_reason_once(vox_log: Path) -> None:
    await _call_not_a_number()
    contents = vox_log.read_text()
    assert contents.count("non-finite float") == 1, contents


async def test_a_result_fastmcp_refuses_is_still_an_error_result(
    vox_log: Path,
) -> None:
    result = await _call_not_a_number()
    assert result.is_error


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("speak", {"mode": "y", "voice": "benno"}),
        ("notify", {"mode": "n"}),
        ("nope", {}),
    ],
    ids=["undeclared-argument", "invalid-value", "unknown-tool"],
)
async def test_a_refusal_leaves_one_warning_and_no_traceback(
    vox_log: Path, name: str, arguments: dict[str, object]
) -> None:
    await _call(name, arguments)
    assert len(_warnings(vox_log)) == 1, vox_log.read_text()
    assert "Traceback" not in vox_log.read_text()


async def test_a_refused_argument_value_stays_out_of_vox_log(vox_log: Path) -> None:
    await _call("notify", {"mode": "SECRET-VALUE-7"})
    assert "SECRET-VALUE-7" not in vox_log.read_text()


async def test_a_failing_gate_step_leaves_one_traceback(
    vox_log: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_name: str, _directory: Path) -> NoReturn:
        msg = "enablement state unreadable"
        raise OSError(msg)

    monkeypatch.setattr(EnablementTool, "dormant_reply", staticmethod(broken))
    with pytest.raises(MCPError):
        await _call("notify", {"mode": "y"})
    contents = vox_log.read_text()
    assert contents.count("Traceback (most recent call last)") == 1, contents
    assert "OSError: enablement state unreadable" in contents


@pytest.fixture
def gate_log(vox_log: Path) -> Iterator[BufferingHandler]:
    """Keep the gate's records as logged, with vox.log configured as in the server."""
    kept = BufferingHandler(capacity=1000)
    gate_logger = logging.getLogger("punt_vox.mcp.call_gate")
    gate_logger.addHandler(kept)
    yield kept
    gate_logger.removeHandler(kept)


def _messages(kept: BufferingHandler) -> list[str]:
    return [record.getMessage() for record in kept.buffer]


async def test_an_undeclared_argument_refusal_names_the_error_and_keys(
    gate_log: BufferingHandler,
) -> None:
    await _call("speak", {"mode": "y", "bad\nkey": 1})
    assert _messages(gate_log)[-1] == (
        "mic:speak refused: UndeclaredArgumentError ('bad\\nkey',)"
    )


@pytest.mark.parametrize(
    ("name", "arguments"),
    [("speak", {"mode": "y", "bad\nkey": 1}), ("no\npe", {})],
    ids=["undeclared-argument", "unknown-tool"],
)
async def test_a_refusal_keeps_caller_line_breaks_escaped(
    gate_log: BufferingHandler, name: str, arguments: dict[str, object]
) -> None:
    await _call(name, arguments)
    assert not any("\n" in message for message in _messages(gate_log)), _messages(
        gate_log
    )


async def test_an_unknown_tool_refusal_names_the_tool_by_repr(
    gate_log: BufferingHandler,
) -> None:
    await _call("no\npe", {})
    assert _messages(gate_log) == ["mic call refused: unknown tool 'no\\npe'"]


async def test_a_key_with_a_line_break_is_one_vox_log_line(vox_log: Path) -> None:
    await _call("speak", {"mode": "y", "bad\nkey": 1})
    refused = [
        line for line in vox_log.read_text().splitlines() if "mic:speak refused" in line
    ]
    assert len(refused) == 1, vox_log.read_text()


@pytest.mark.parametrize("vox_level", ["debug"])
async def test_a_call_argument_stays_out_of_vox_log_at_debug(vox_log: Path) -> None:
    await _call("notify", {"mode": "SENTINEL-ARG-42"})
    assert vox_log.read_text().count("SENTINEL-ARG-42") == 0


@pytest.mark.parametrize("vox_level", ["debug"])
async def test_other_fastmcp_debug_records_still_reach_vox_log(vox_log: Path) -> None:
    async with Client(mcp) as client:
        await client.list_tools()
    assert "Handler called: list_tools" in vox_log.read_text()


def _meeting_tool(barrier: threading.Barrier) -> Callable[[], str]:
    """Return a sync tool that answers whether another call reached it meanwhile."""

    def meet() -> str:
        """Wait briefly at the barrier: a second call inside the wait meets this one."""
        try:
            barrier.wait(timeout=0.5)
        except threading.BrokenBarrierError:
            return "alone"
        return "met"

    return meet


async def test_two_calls_run_one_at_a_time() -> None:
    server = FastMCP("gated", middleware=[MicCallGate(CurrentCaller())])
    server.tool(_meeting_tool(threading.Barrier(2)), name="meet")
    async with Client(server) as client:
        replies = await asyncio.gather(
            client.call_tool_mcp("meet", {}), client.call_tool_mcp("meet", {})
        )
    assert [_text(reply) for reply in replies] == ["alone", "alone"]


# Calls whose own checks reject a caller's value, each carrying CALLER-SENTINEL.
_REJECTED_INPUT: dict[str, tuple[str, dict[str, object], str]] = {
    "unmute-setting": ("unmute", {"text": "hi", "stability": 7.25}, "got 7.25"),
    "unmute-segment": (
        "unmute",
        {"segments": [{"text": "hi", "CALLER-SENTINEL": "x"}]},
        "CALLER-SENTINEL",
    ),
    "rec-segment": (
        "rec",
        {"subcommand": "new", "segments": [{"text": "hi", "CALLER-SENTINEL": "x"}]},
        "CALLER-SENTINEL",
    ),
}


@pytest.mark.parametrize("vox_level", ["info", "debug"])
@pytest.mark.parametrize("case", list(_REJECTED_INPUT))
async def test_a_rejected_caller_value_stays_out_of_vox_log(
    vox_log: Path, case: str
) -> None:
    name, arguments, sentinel = _REJECTED_INPUT[case]
    await _call(name, arguments)
    assert vox_log.read_text().count(sentinel) == 0, vox_log.read_text()


@pytest.mark.parametrize("case", list(_REJECTED_INPUT))
async def test_a_rejected_caller_value_reaches_the_caller(
    vox_log: Path, case: str
) -> None:
    name, arguments, sentinel = _REJECTED_INPUT[case]
    result = await _call(name, arguments)
    assert sentinel in _text(result)
