"""``MicCallGate`` -- the FastMCP middleware every ``mic`` tool call passes through."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final, override

from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware
from fastmcp.tools import ToolResult

from punt_vox.core import usage
from punt_vox.core.logging_config import reapply_client_log_level
from punt_vox.mcp.enablement import EnablementTool
from punt_vox.mcp.input_error import CallerInputError

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from fastmcp.server.context import Context
    from fastmcp.server.middleware import CallNext, MiddlewareContext
    from mcp_types import CallToolRequestParams

    from punt_vox.mcp.current_caller import CurrentCaller

__all__ = ["MicCallGate", "UndeclaredArgumentError"]

logger = logging.getLogger(__name__)


@final
class UndeclaredArgumentError(ToolError):
    """A call named an argument its tool does not declare."""


@final
class MicCallGate(Middleware):
    """Name, check and observe each ``mic`` tool call before the tool runs.

    The middleware chain is the one path every invocation takes, so this is where
    the long-lived server picks up a ``vox log`` change (re-applying the level means
    a change takes hold within a call or two, so DEBUG records ship and
    ``mic:status`` is honest), where each call is named in vox.log, and where a
    call in a repository with vox turned off is answered without running the tool.

    Each failure is logged once, so the gate logs only what nothing else records:
    an undeclared argument, an unknown tool, and the reason for a result fastmcp
    refuses after the tool ran. fastmcp logs a failing tool with its traceback and
    an argument its model rejects, and the mcp request runner logs, with its
    traceback, any exception that escapes the gate.

    Calls run one at a time. fastmcp runs a synchronous tool on a worker thread,
    so without the gate's lock two calls would share the session at once: a
    ``mic:notify`` reading the speak setting while a ``mic:speak`` writes it could
    overwrite the caller's explicit choice. The tools stay on the worker threads,
    so a long call never stalls the event loop; they just never overlap.
    """

    __slots__ = ("_caller", "_lock")

    _caller: CurrentCaller
    _lock: asyncio.Lock

    def __new__(cls, caller: CurrentCaller) -> Self:
        """Create a gate for the calls *caller* notes, run one at a time."""
        self = super().__new__(cls)
        self._caller = caller
        self._lock = asyncio.Lock()
        return self

    @override
    async def on_call_tool(
        self,
        context: MiddlewareContext[CallToolRequestParams],
        call_next: CallNext[CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        """Wait for the call before, then admit this call and run it."""
        async with self._lock:
            return await self._call(context, call_next, self._caller.directory)

    @staticmethod
    async def _call(
        context: MiddlewareContext[CallToolRequestParams],
        call_next: CallNext[CallToolRequestParams, ToolResult],
        directory: Path,
    ) -> ToolResult:
        """Re-apply the log level, name the tool, admit the call, then run it."""
        name = context.message.name
        with usage.span("mcp", name):
            reapply_client_log_level()
            reply = await MicCallGate._admit(context, directory)
            result = (
                await MicCallGate._run(context, call_next)
                if reply is None
                else ToolResult(content=reply, structured_content={"result": reply})
            )
            usage.mcp_result(result.content)
            return result

    @staticmethod
    async def _run(
        context: MiddlewareContext[CallToolRequestParams],
        call_next: CallNext[CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        """Run the tool, logging the reason for a result fastmcp refuses.

        fastmcp logs a ``ToolError`` it raises itself, such as for a result JSON
        cannot carry, as a bare ``Error calling tool`` line with no reason. A
        tool's own exception reaches here wrapped in a ``ToolError`` whose message
        opens with that same phrase, and fastmcp has already logged it with its
        traceback, so only the others are logged here. Their message is fastmcp's
        own text, not the caller's. A ``CallerInputError`` quotes the caller's
        value, so it is never logged here either.
        """
        name = context.message.name
        try:
            return await call_next(context)
        except ToolError as exc:
            is_wrapped = str(exc).startswith(f"Error calling tool {name!r}")
            if not (is_wrapped or isinstance(exc, CallerInputError)):
                logger.error("mic:%s failed: %s: %s", name, type(exc).__name__, exc)
            raise

    @staticmethod
    async def _admit(
        context: MiddlewareContext[CallToolRequestParams],
        directory: Path,
    ) -> str | None:  # None admits the call: run the tool
        """Check the arguments; answer the dormant reply, or None to run the tool."""
        name = context.message.name
        await MicCallGate._check_call(
            context.fastmcp_context, name, context.message.arguments or {}
        )
        return EnablementTool.dormant_reply(name, directory)

    @staticmethod
    async def _check_call(
        # None only outside a request; a tool call always carries its context.
        fastmcp_context: Context | None,
        name: str,
        arguments: Mapping[str, object],
    ) -> None:
        """Name the call in vox.log, or refuse a key the tool did not declare.

        The tool's argument model silently drops undeclared keys, so a caller
        sending an unsupported parameter (``voice=`` on ``mic:speak``) would see a
        success while the intended write never landed. Naming the offending key
        turns that silent drop into a diagnostic failure. An unknown tool is left
        for the server to refuse, but logged here: fastmcp refuses it silently.

        A name or key that is not one of the server's own is the caller's text, so
        it is logged by repr: a line break in it stays escaped in the record.
        """
        if fastmcp_context is None:
            return
        tool = await fastmcp_context.fastmcp.get_tool(name)
        if tool is None:
            logger.warning("mic call refused: unknown tool %r", name)
            return
        logger.info("mic:%s", name)
        extras = sorted(set(arguments) - set(tool.parameters.get("properties", {})))
        if extras:
            logger.warning(
                "mic:%s refused: %s %r",
                name,
                UndeclaredArgumentError.__name__,
                tuple(extras),
            )
            msg = f"unexpected argument(s) for mic:{name}: {', '.join(extras)}"
            raise UndeclaredArgumentError(msg)
