"""Which session the ``mic`` call being answered belongs to."""

from __future__ import annotations

import logging
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Self, final, override

from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware

from punt_vox.core.types.caller_facts import CALLER_ARGUMENT, CallerFacts

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fastmcp.server.middleware import CallNext, MiddlewareContext
    from fastmcp.tools import ToolResult
    from mcp_types import CallToolRequestParams

__all__ = ["CurrentCaller", "MalformedCallerError", "UnidentifiedCallerError"]

logger = logging.getLogger(__name__)


@final
class MalformedCallerError(ToolError):
    """A call named its caller in a shape the server does not accept."""


@final
class UnidentifiedCallerError(ToolError):
    """A call that changes a session did not say which session is calling."""


_UNIDENTIFIED = (
    "vox cannot tell which session is making this call. "
    "In Claude Code the vox plugin's hook names the session: check that the plugin "
    "is installed and up to date, that hooks are not disabled, and that the server "
    "is registered as `mic`, then restart Claude Code. For Claude Desktop, run "
    "`vox desktop install` again and restart it."
)


@final
class CurrentCaller(Middleware):
    """The caller of each call, taken off its arguments before the tool runs.

    The plugin's hook writes it there; no tool sees it and no schema shows it.
    Each call keeps its own, so a call given up on while its tool still runs
    never reads the session of the next. A server started for an app that has no
    sessions acts for the settings of its directory instead.
    """

    __slots__ = ("_facts", "_sessionless")

    _facts: ContextVar[CallerFacts | None]  # None: the call named no caller.
    _sessionless: bool

    def __new__(cls) -> Self:
        """Start with no call, for an app that has sessions."""
        self = super().__new__(cls)
        self._facts = ContextVar("mic_caller", default=None)
        self._sessionless = False
        return self

    def serve(self, *, sessionless: bool) -> None:
        """Say whether the app has no sessions, before the first call arrives."""
        self._sessionless = sessionless

    @override
    async def on_call_tool(
        self,
        context: MiddlewareContext[CallToolRequestParams],
        call_next: CallNext[CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        """Note who is calling, then pass the call on without that argument.

        Raises:
            MalformedCallerError: If the caller is not two ids and a directory.
        """
        message = context.message
        try:
            arguments = self.admit(message.arguments or {})
        except MalformedCallerError as exc:
            logger.warning("mic:%r refused: %s", message.name, exc)
            raise
        named = message.model_copy(update={"arguments": arguments})
        return await call_next(context.copy(message=named))

    def admit(self, arguments: Mapping[str, object]) -> dict[str, object]:
        """Take the caller off *arguments* and return the rest.

        Raises:
            MalformedCallerError: If the caller is not two ids and a directory.
        """
        rest = dict(arguments)
        named = rest.pop(CALLER_ARGUMENT, None)
        try:
            facts = None if named is None else CallerFacts.from_argument(named)
        except ValueError as exc:
            raise MalformedCallerError(str(exc)) from exc
        self._facts.set(facts)
        return rest

    @property
    def session(self) -> str | None:
        """Return the calling session's id; ``None`` when the call named none."""
        facts = self._facts.get()
        return None if facts is None or self._sessionless else facts.session_id

    @property
    def directory(self) -> Path:
        """Return where the calling session works now.

        A call that named no caller works where this server was started, and an
        app with no sessions always does.
        """
        facts = self._facts.get()
        if facts is None or self._sessionless:
            return Path.cwd()
        return Path(facts.cwd)

    @property
    def unidentified(self) -> str | None:
        """Return why the call cannot act for its session; ``None`` when it can."""
        known = self._sessionless or self._facts.get() is not None
        return None if known else _UNIDENTIFIED

    def require(self) -> str | None:
        """Return the session to change; ``None`` for an app with no sessions.

        Raises:
            UnidentifiedCallerError: If the app has sessions and the call did not
                say which one is calling.
        """
        if self._sessionless:
            return None
        facts = self._facts.get()
        if facts is None:
            msg = f"{_UNIDENTIFIED} Nothing was changed."
            raise UnidentifiedCallerError(msg)
        return facts.session_id
