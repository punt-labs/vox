"""Lay out one point of a handoff that the person left open."""

from __future__ import annotations

from typing import Self, final

from punt_vox.cli.commands.voice_call_wire_line import WireLine

__all__ = ["UnresolvedItem"]


@final
class UnresolvedItem:
    """One ``unresolved`` entry of a handoff reply, as the session reads it.

    Voxd sends two shapes: a brief question with its ``ask`` (deferred or not
    discussed), and an open point with only its ``text``.
    """

    __slots__ = ("_item",)
    _item: dict[str, object]

    def __new__(cls, item: dict[str, object]) -> Self:
        """Wrap one entry of the reply's ``unresolved`` list."""
        self = super().__new__(cls)
        self._item = item
        return self

    def line(self) -> str:
        """Return the ``handoff unresolved ...`` line for this entry."""
        question = self._item.get("question")
        head = "handoff unresolved"
        if question is not None:
            head = f"{head} {WireLine(question).line()}"
        return f"{head} ({self._label()}): {self._words()}"

    def _label(self) -> str:
        return WireLine(self._item.get("why", "open")).line()

    def _words(self) -> str:
        if self._item.get("question") is None:
            return WireLine(self._item.get("text", "")).line()
        return WireLine(self._item.get("ask", "")).line()
