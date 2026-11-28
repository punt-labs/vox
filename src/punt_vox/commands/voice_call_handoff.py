"""Lay out a call's handoff the way the coding session reads it."""

from __future__ import annotations

from typing import Self, cast, final

from punt_vox.client_errors import VoxdProtocolError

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
        found = [self._status_line()]
        found.extend(self._answer(a) for a in self._items("answers"))
        found.extend(f"handoff decision: {t}" for t in self._texts("decisions"))
        found.extend(f"handoff instruction: {t}" for t in self._texts("instructions"))
        found.extend(self._unresolved(u) for u in self._items("unresolved"))
        return found

    @staticmethod
    def _unsealed(call_id: str, *, running: bool) -> str:
        if running:
            return "handoff: collecting (the call has not ended)"
        return (
            f"handoff: unsealed (recover it with vox call handoff --call-id {call_id})"
        )

    def _status_line(self) -> str:
        reason = self._wire.get("partial_reason")
        status = self._wire["status"]
        return f"handoff: {status} ({reason})" if reason else f"handoff: {status}"

    @staticmethod
    def _answer(item: dict[str, object]) -> str:
        choice = f" [{item['choice']}]" if item.get("choice") else ""
        return (
            f"handoff answer {item.get('question', '?')}{choice} {item.get('said', '')}"
        )

    @staticmethod
    def _unresolved(item: dict[str, object]) -> str:
        why = item.get("why", "open")
        if "question" not in item:
            return f"handoff unresolved ({why}): {item.get('text', '')}"
        return f"handoff unresolved {item['question']} ({why}): {item.get('ask', '')}"

    def _texts(self, key: str) -> list[str]:
        value: object = self._wire.get(key)
        return (
            [str(t) for t in cast("list[object]", value)]
            if isinstance(value, list)
            else []
        )

    def _items(self, key: str) -> list[dict[str, object]]:
        value: object = self._wire.get(key)
        entries = cast("list[object]", value) if isinstance(value, list) else []
        return [cast("dict[str, object]", e) for e in entries if isinstance(e, dict)]
