"""Lay out one point of a handoff that the person left open."""

from __future__ import annotations

from typing import Self, final

__all__ = ["UnresolvedItem"]


@final
class UnresolvedItem:
    """One ``unresolved`` entry of a handoff reply, as the session reads it.

    Voxd sends two shapes: a brief question nobody settled (``question`` and
    ``ask``), and a note it never saw confirmed (``kind`` and ``text`` always,
    ``question`` only when the note answered one). A note's ``question`` is
    present but ``None`` when it answered none.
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
            head = f"{head} {question}"
        return f"{head} ({self._label()}): {self._words()}"

    def _label(self) -> str:
        why = self._item.get("why", "open")
        kind = self._item.get("kind")
        return f"{why} {kind}" if why == "unconfirmed" and kind else str(why)

    def _words(self) -> object:
        # An unconfirmed note's words are all there is: it has no brief ask.
        if self._item.get("question") is None or self._item.get("why") == "unconfirmed":
            return self._item.get("text", "")
        return self._item.get("ask", "")
