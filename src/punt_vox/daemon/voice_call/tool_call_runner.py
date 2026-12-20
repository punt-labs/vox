"""Answer the agent's client tool calls and keep the record the report reads."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.voice_call.boss_tools import BossTools
from punt_vox.daemon.voice_call.call_log import CallLog
from punt_vox.daemon.voice_call.tool_reply import ToolReply
from punt_vox.daemon.voice_call.tool_trace import ToolTrace

if TYPE_CHECKING:
    from punt_vox.daemon.voice_agent.events import ClientToolCall
    from punt_vox.daemon.voice_agent.session import Conversation
    from punt_vox.daemon.voice_agent.trace import EventTrace

__all__ = ["ToolCallRunner"]


@final
class ToolCallRunner:
    """Run each tool call through the boss tools and send the agent its result."""

    __slots__ = ("_answered", "_calls", "_tools", "_trace")
    _tools: BossTools
    _trace: EventTrace
    _calls: list[dict[str, object]]  # Every one the call made, for the report.
    _answered: int  # Every one, for the end line; the history is capped.

    def __new__(cls, tools: BossTools, trace: EventTrace) -> Self:
        """Bind the call's tools and trace, with no call answered yet."""
        self = super().__new__(cls)
        self._tools, self._trace = tools, trace
        self._calls, self._answered = [], 0
        return self

    @property
    def answered(self) -> int:
        """Return how many tool calls were answered."""
        return self._answered

    def history(self) -> list[dict[str, object]]:
        """Return every tool call made, with its arguments only where allowed."""
        return list(self._calls)

    async def answer(self, conv: Conversation, call: ClientToolCall) -> None:
        """Answer ``call``, log it, and send the agent its result."""
        result, is_error = await self._tools.answer(call.tool_name, call.parameters)
        try:
            answer = ToolReply.from_wire(result, is_error=is_error)
        except ValueError as exc:  # JSONDecodeError included: the call survives.
            CallLog.unreadable(call.tool_name, exc)
            answer = ToolReply.failed("tool reply was unreadable")
        CallLog.tool(call.tool_name, answer)
        self._calls.append(
            {
                "tool": call.tool_name,
                "arguments": call.parameters
                if BossTools.keeps_arguments(call.tool_name)
                else {},
                "error": answer.is_error,
            }
        )
        self._answered += 1
        try:
            if call.expects_response:
                await conv.send_tool_result(
                    call.tool_call_id, answer.result, is_error=answer.is_error
                )
        finally:
            if not answer.is_error:
                ToolTrace(self._trace).record(call, answer.result)
