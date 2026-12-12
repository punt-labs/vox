"""``MicCallGate`` -- the FastMCP middleware every ``mic`` tool call passes through."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, final, override

from fastmcp.exceptions import NotFoundError, ToolError, ValidationError
from fastmcp.server.middleware import Middleware
from fastmcp.tools import ToolResult

from punt_vox import usage
from punt_vox.logging_config import reapply_client_log_level
from punt_vox.server_enablement import EnablementTool

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fastmcp.server.context import Context
    from fastmcp.server.middleware import CallNext, MiddlewareContext
    from mcp_types import CallToolRequestParams

__all__ = ["MicCallGate", "UndeclaredArgumentError"]

logger = logging.getLogger(__name__)


@final
class UndeclaredArgumentError(ToolError):
    """A call named an argument its tool does not declare."""


# What is raised when a call is declined rather than when a tool breaks: the
# gate's own argument check, fastmcp's argument validation and an unknown tool.
# A tool's own failure reaches the gate as a plain ToolError chained from it.
_REFUSALS = (UndeclaredArgumentError, ValidationError, NotFoundError)


@final
class MicCallGate(Middleware):
    """Name, check and observe each ``mic`` tool call before the tool runs.

    The middleware chain is the one path every invocation takes, so this is where
    the long-lived server picks up a ``vox log`` change (re-applying the level means
    a change takes hold within a call or two, so DEBUG records ship and
    ``mic:status`` is honest), where each call and its outcome are named in vox.log,
    and where a call in a repository with vox turned off is answered without
    running the tool.
    """

    __slots__ = ()

    @override
    async def on_call_tool(
        self,
        context: MiddlewareContext[CallToolRequestParams],
        call_next: CallNext[CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        """Re-apply the log level, name the tool, check its arguments, then run it.

        A refused call (an undeclared argument, an argument of the wrong type, an
        unknown tool) is logged as a warning and a failed tool with its traceback;
        either way the exception goes back to the server unchanged.
        """
        name = context.message.name
        with usage.span("mcp", name):
            reapply_client_log_level()
            logger.info("mic:%s", name)
            try:
                result = await self._answer(context, call_next)
            except _REFUSALS as exc:
                logger.warning("mic:%s refused: %s", name, exc)
                raise
            except Exception:
                logger.exception("mic:%s failed", name)
                raise
            usage.mcp_result(result.content)
            return result

    async def _answer(
        self,
        context: MiddlewareContext[CallToolRequestParams],
        call_next: CallNext[CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        """Check the arguments, then run the tool or give the dormant reply."""
        name = context.message.name
        await self._reject_unknown_arguments(
            context.fastmcp_context, name, context.message.arguments or {}
        )
        reply = EnablementTool.dormant_reply(name)
        if reply is not None:
            return ToolResult(content=reply, structured_content={"result": reply})
        return await call_next(context)

    @staticmethod
    async def _reject_unknown_arguments(
        # None only outside a request; a tool call always carries its context.
        fastmcp_context: Context | None,
        name: str,
        arguments: Mapping[str, object],
    ) -> None:
        """Raise ``UndeclaredArgumentError`` for a key the tool did not declare.

        The tool's argument model silently drops undeclared keys, so a caller
        sending an unsupported parameter (``voice=`` on ``mic:speak``) would see a
        success while the intended write never landed. Naming the offending key
        turns that silent drop into a diagnostic failure.
        """
        if fastmcp_context is None:
            return
        tool = await fastmcp_context.fastmcp.get_tool(name)
        if tool is None:
            return
        declared = set(tool.parameters.get("properties", {}))
        extras = sorted(set(arguments) - declared)
        if extras:
            msg = f"unexpected argument(s) for mic:{name}: {', '.join(extras)}"
            raise UndeclaredArgumentError(msg)
