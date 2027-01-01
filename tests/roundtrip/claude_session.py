"""Read one headless ``claude -p`` run's stream-json events."""

from __future__ import annotations

import json
import subprocess
from typing import Self, cast, final

import pytest

type Event = dict[str, object]  # one stream-json line, as Claude Code emits it


@final
class ClaudeSession:
    """The events of one ``claude -p --output-format stream-json`` run.

    ``cost`` returns the cost of a run that succeeded, and fails the test
    otherwise. ``verified_cost`` also requires exactly one call, to the expected
    tool. A run with no call is reported with what explains it: the plugin's MCP
    server status when the session started, whether the tool was offered to the
    model, and what the model said instead. The API key never appears in a report.
    """

    __slots__ = ("_api_key", "_events", "_run")

    _run: subprocess.CompletedProcess[str]
    _api_key: str
    # None when stdout is not stream-json; the raw stdout is reported instead.
    _events: list[Event] | None

    def __new__(cls, run: subprocess.CompletedProcess[str], api_key: str) -> Self:
        self = super().__new__(cls)
        self._run = run
        self._api_key = api_key
        try:
            self._events = [
                cast("Event", json.loads(line)) for line in run.stdout.splitlines()
            ]
        except json.JSONDecodeError:
            self._events = None
        return self

    def verified_cost(self, tool: str) -> float:
        """Return the cost of a successful run that called ``tool`` once."""
        cost = self.cost()
        calls = [
            str(block.get("name"))
            for block in self._blocks()
            if block.get("type") == "tool_use"
        ]
        if calls != [tool]:
            pytest.fail(self._redact(self._missing_call(tool, calls)))
        return cost

    def cost(self) -> float:
        """Return the cost of a successful run, whatever it called."""
        if self._events is None:
            # A malformed stream is the whole transcript: report its tail.
            self._fail(self._redact(self._run.stdout)[-1500:])
        result = self._of_type("result")
        if (
            self._run.returncode != 0
            or not result
            or result[-1].get("subtype") != "success"
            or result[-1].get("is_error")
        ):
            last = result[-1] if result else {}
            self._fail(str(last.get("result") or last.get("subtype", "no result")))
        return float(cast("float", result[-1]["total_cost_usd"]))

    def _missing_call(self, tool: str, calls: list[str]) -> str:
        init = next(iter(self._of_type("system")), {})
        servers = cast("list[Event]", init.get("mcp_servers", []))
        plugin = tool.removeprefix("mcp__plugin_").split("_mic__", 1)[0]
        server = f"plugin:{plugin}:mic"
        status = next(
            (str(s.get("status")) for s in servers if s.get("name") == server),
            "absent",
        )
        offered = tool in cast("list[str]", init.get("tools", []))
        # Redacted before the cut below, which could split the key past matching.
        replies = self._redact(
            " ".join(
                str(block.get("text"))
                for block in self._blocks()
                if block.get("type") == "text"
            )
        )
        return (
            f"Claude must call {tool} once; it called {calls}. "
            f"{server} was {status} at session start; "
            f"{tool} was {'offered' if offered else 'not offered'}. "
            f"Model said: {replies[-1000:] or '(nothing)'}"
        )

    def _of_type(self, kind: str) -> list[Event]:
        return [event for event in self._events or [] if event.get("type") == kind]

    def _blocks(self) -> list[Event]:
        return [
            block
            for event in self._of_type("assistant")
            for block in cast("list[Event]", cast("Event", event["message"])["content"])
        ]

    def _fail(self, detail: str) -> None:
        # Only stderr is cut, so the reason survives a long stderr; it is
        # redacted before the cut, which could split the key past matching.
        stderr = self._redact(self._run.stderr)[-1500:]
        diagnostic = self._redact(f"{detail}\n{stderr}").strip()
        pytest.fail(f"Claude Code failed (exit {self._run.returncode}): {diagnostic}")

    def _redact(self, text: str) -> str:
        return text.replace(self._api_key, "[redacted]")
