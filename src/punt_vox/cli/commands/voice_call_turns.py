"""The spoken turns and tool calls of a call status, as terminal lines."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Self, cast, final

from punt_vox.cli.commands.voice_call_wire_line import WireLine

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["CallTurns"]

_TEXT_WIDTH = 72


@final
class CallTurns:
    """What was said and which tools ran, read from one ``call_status`` reply."""

    __slots__ = ("_tool_calls", "_transcript")
    _transcript: list[dict[str, object]]
    _tool_calls: list[dict[str, object]]

    def __new__(cls, status: Mapping[str, object]) -> Self:
        """Read the ``transcript`` and ``tool_calls`` lists of *status*."""
        self = super().__new__(cls)
        self._transcript = cls._entries(status, "transcript")
        self._tool_calls = cls._entries(status, "tool_calls")
        return self

    def tool_count(self) -> int:
        """Return how many tool calls the agent made so far."""
        return len(self._tool_calls)

    def last(self) -> str:
        """Return the latest turn as ``role: text``, clipped to a line; else empty."""
        if not self._transcript:
            return ""
        latest = self._transcript[-1]
        text = WireLine(latest.get("text", "")).line()
        if len(text) > _TEXT_WIDTH:
            text = text[: _TEXT_WIDTH - 3] + "..."
        return f"{WireLine(latest.get('role', '?')).line()}: {text}"

    def lines(self) -> list[str]:
        """Return every turn as ``role: text``, then every tool call, one line each.

        A turn is the agent's or the person's own words, so each field is made one
        line: no line but the handoff block may begin ``handoff``.
        """
        turns = [
            "{}: {}".format(
                WireLine(turn.get("role", "?")).line(),
                WireLine(turn.get("text", "")).line(),
            )
            for turn in self._transcript
        ]
        return [*turns, *(self._tool_line(call) for call in self._tool_calls)]

    @staticmethod
    def _tool_line(call: dict[str, object]) -> str:
        """Return one tool call as ``tool: name(args) -> ok|error``."""
        outcome = "error" if call.get("error") else "ok"
        name, arguments = call.get("tool", "?"), call.get("arguments", {})
        return (
            f"tool: {WireLine(name).line()}({WireLine(arguments).line()}) -> {outcome}"
        )

    @staticmethod
    def _entries(
        status: Mapping[str, object], key: Literal["transcript", "tool_calls"]
    ) -> list[dict[str, object]]:
        """Return the dict entries of a list field of *status*, skipping the rest."""
        value: object = status.get(key)
        entries = cast("list[object]", value) if isinstance(value, list) else []
        return [
            cast("dict[str, object]", entry)
            for entry in entries
            if isinstance(entry, dict)
        ]
