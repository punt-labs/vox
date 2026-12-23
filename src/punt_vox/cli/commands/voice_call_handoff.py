"""Lay out a call's handoff the way the coding session reads it."""

from __future__ import annotations

from typing import Self, cast, final

from punt_vox.cli.commands.voice_call_unresolved import UnresolvedItem
from punt_vox.cli.commands.voice_call_wire_line import WireLine
from punt_vox.core.client_errors import VoxdProtocolError

__all__ = ["HandoffView"]

_STATUSES = frozenset({"collecting", "complete", "partial"})


@final
class HandoffView:
    """One handoff reply of voxd, as ``handoff ...`` lines for the session.

    The lines are the contract with ``plugin/commands/call.md``: the session
    acts on the ``answer``, ``decision`` and ``instruction`` lines and asks
    again only about the ``unresolved`` ones.
    """

    __slots__ = ("_wire",)
    _wire: dict[str, object]

    def __new__(cls, wire: object) -> Self:
        """Wrap a handoff.

        Raises:
            VoxdProtocolError: If *wire* is not a handoff with a known status.
        """
        fields = cast("dict[str, object]", wire) if isinstance(wire, dict) else {}
        if fields.get("status") not in _STATUSES:
            raise VoxdProtocolError(f"Unexpected call handoff: {wire!r}")
        self = super().__new__(cls)
        self._wire = fields
        return self

    @property
    def sealed(self) -> bool:
        """Return whether the handoff is final: complete or partial."""
        return self._wire["status"] != "collecting"

    def lines(self, call_id: str, *, running: bool) -> list[str]:
        """Return the handoff block: its status, then one line per item.

        ``running`` says whether the call has not ended; it chooses between
        waiting for the call and recovering a handoff the CLI could not read
        sealed.
        """
        if not self.sealed:
            return [self._unsealed(call_id, running=running)]
        found = [self._status_line(), *self._storage_warning()]
        found.extend(self._answer(a) for a in self._items("answers"))
        found.extend(
            f"handoff decision: {WireLine(t).line()}" for t in self._texts("decisions")
        )
        found.extend(
            f"handoff instruction: {WireLine(t).line()}"
            for t in self._texts("instructions")
        )
        found.extend(UnresolvedItem(u).line() for u in self._items("unresolved"))
        return found

    @staticmethod
    def _unsealed(call_id: str, *, running: bool) -> str:
        if running:
            return "handoff: collecting (the call has not ended)"
        return (
            f"handoff: unsealed (recover it with vox call handoff --call-id {call_id})"
        )

    def _storage_warning(self) -> list[str]:
        """Return a line of its own when the notes may not be on disk.

        It never replaces the partial reason: a hang-up and a failed write are
        two facts, and the session needs both.
        """
        if self._wire.get("stored") is not False:
            return []
        warning = (
            "handoff warning: the handoff file could not be written, "
            "so notes may be lost"
        )
        return [warning]

    def _status_line(self) -> str:
        reason = self._wire.get("partial_reason")
        status = self._wire["status"]
        return (
            f"handoff: {status} ({WireLine(reason).line()})"
            if reason
            else f"handoff: {status}"
        )

    @staticmethod
    def _answer(item: dict[str, object]) -> str:
        choice = f" [{WireLine(item['choice']).line()}]" if item.get("choice") else ""
        question = WireLine(item.get("question", "?")).line()
        return (
            f"handoff answer {question}{choice} {WireLine(item.get('said', '')).line()}"
        )

    def _texts(self, key: str) -> list[str]:
        return [str(t) for t in self._entries(key)]

    def _items(self, key: str) -> list[dict[str, object]]:
        return [
            cast("dict[str, object]", e)
            for e in self._entries(key)
            if isinstance(e, dict)
        ]

    def _entries(self, key: str) -> list[object]:
        value: object = self._wire.get(key)
        return cast("list[object]", value) if isinstance(value, list) else []
