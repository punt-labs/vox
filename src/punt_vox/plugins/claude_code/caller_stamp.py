"""Name the caller on each ``mic`` tool call before Claude Code sends it."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, cast, final

from punt_vox.core.types.caller_facts import CALLER_ARGUMENT, CallerFacts

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = ["CallerStamp"]

logger = logging.getLogger(__name__)


@final
class CallerStamp:
    """The answer to one PreToolUse event for a ``mic`` tool.

    An MCP server is never told which session or agent is calling, or where the
    session works now; only a hook is. So the hook writes all three into the
    call's arguments, over anything the model put there. It decides nothing
    about permission, except that a call whose payload it cannot read is denied:
    sent on, it would name no one.
    """

    __slots__ = ("_main_agent", "_payload")

    _main_agent: Callable[[], str]
    _payload: Mapping[str, object]

    def __new__(
        cls, payload: Mapping[str, object], main_agent: Callable[[], str]
    ) -> Self:
        """Answer *payload*; *main_agent* names the agent of a main-thread call."""
        self = super().__new__(cls)
        self._payload = payload
        self._main_agent = main_agent
        return self

    def answer(self) -> dict[str, object]:
        """Return the hook output: the call's arguments, naming the caller.

        With no caller to name the arguments name none, whatever the model
        wrote, and the server says what is missing.
        """
        arguments = self._payload.get("tool_input")
        if not isinstance(arguments, dict):
            return CallerStamp._output(
                permissionDecision="deny",
                permissionDecisionReason=(
                    "vox could not read this tool call, so it cannot tell which "
                    "session is making it. Nothing was changed. Try the call again."
                ),
            )
        updated = dict(cast("dict[str, object]", arguments))
        updated.pop(CALLER_ARGUMENT, None)
        try:
            updated[CALLER_ARGUMENT] = self._facts().to_argument()
        except (ValueError, OSError) as exc:
            logger.warning("mic call sent on with no caller named: %s", exc)
        return CallerStamp._output(updatedInput=updated)

    def _facts(self) -> CallerFacts:
        """Return who is calling.

        Raises:
            ValueError: If the payload names no usable session or cwd, or the main
                thread's process cannot be established.
            OSError: If the system cannot say what a process's parent is.
        """
        session, agent = self._payload.get("session_id"), self._payload.get("agent_id")
        # Claude Code names an agent only inside a subagent.
        return CallerFacts.from_argument(
            {
                "session_id": session,
                "agent_id": agent or self._main_agent(),
                "cwd": self._payload.get("cwd"),
            }
        )

    @staticmethod
    def _output(**fields: object) -> dict[str, object]:
        """Return *fields* as Claude Code reads a PreToolUse hook's answer."""
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", **fields}}
