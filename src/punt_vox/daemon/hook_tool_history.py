"""Bounded tool history and its curated projection."""

from __future__ import annotations

from itertools import chain
from typing import Self, TypedDict, final

from punt_vox.core.hook_context_projection import (
    HookToolResult,
    HookToolUpdate,
    ToolUpdate,
)
from punt_vox.daemon.hook_failures import HookFailures


class ToolHistoryCheckpoint(TypedDict):
    """Ordered tool and failure windows internal to the worker checkpoint."""

    tools: list[tuple[int, HookToolUpdate]]
    outcomes: list[tuple[int, HookToolUpdate]]


@final
class HookToolHistory:
    """Own tool retention, retry failures and the derived file/result view."""

    __slots__ = ("_failures", "_tools")
    _failures: HookFailures
    _tools: dict[int, ToolUpdate]

    def __new__(cls) -> Self:
        """Create empty history with an independent failure tracker."""
        self = super().__new__(cls)
        self._failures = HookFailures()
        self._tools = {}
        return self

    def ingest(self, sequence: int, event: str, payload: dict[str, object]) -> None:
        """Retain only the newest 48 tool updates."""
        update = ToolUpdate.from_payload(payload, event)
        self._failures.observe(sequence, update)
        self._tools[sequence] = update
        if len(self._tools) > 48:
            del self._tools[min(self._tools)]

    def files_and_results(self) -> tuple[list[str], list[HookToolResult]]:
        """Project bounded files and completed results in sender order."""
        files: dict[str, None] = {}
        results: list[HookToolResult] = []
        for sequence, update in sorted(self._tools.items()):
            if update.file:
                files.pop(update.file, None)
                files[update.file] = None
            if update.completed and update.result:
                results.append(update.as_result(sequence))
        return list(files)[-8:], results[-5:]

    def in_flight(self, since: int) -> str | None:  # None when no tool is running.
        """Return the newest tool begun after ``since`` whose completion is unseen."""
        running = self._unsettled(since)
        return self._tools[max(running)].tool if running else None

    def _unsettled(self, since: int) -> list[int]:
        """Return the starts after ``since`` that no completion has settled.

        Identical parallel calls share a tool and subject, so each completion
        settles the oldest unsettled start, not every start before it.
        """
        waiting: dict[tuple[str, str], list[int]] = {}
        for sequence in sorted(seq for seq in self._tools if seq > since):
            update = self._tools[sequence]
            starts = waiting.setdefault(update.identity, [])
            if not update.completed:
                starts.append(sequence)
            elif starts:
                starts.pop(0)
        return list(chain.from_iterable(waiting.values()))

    def newest(self) -> int:
        """Return the sequence of the newest tool event, 0 when there is none."""
        return max(self._tools, default=0)

    def open_failure(self) -> HookToolResult | None:  # None when no failure remains.
        """Return the newest unresolved failure."""
        return self._failures.latest()

    def checkpoint(self) -> ToolHistoryCheckpoint:
        """Preserve ordered tool history rather than reconstructing it from excerpts."""
        return {
            "tools": [
                (seq, update.checkpoint())
                for seq, update in sorted(self._tools.items())
            ],
            "outcomes": self._failures.checkpoint(),
        }

    def restore(self, checkpoint: ToolHistoryCheckpoint) -> None:
        """Recover both bounded histories before projecting new hooks."""
        self._tools = {seq: ToolUpdate(**fields) for seq, fields in checkpoint["tools"]}
        for seq, fields in checkpoint["outcomes"]:
            self._failures.observe(seq, ToolUpdate(**fields))
