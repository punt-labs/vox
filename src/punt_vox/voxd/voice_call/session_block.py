"""The Claude Code session a call continues, as one block of the opening prompt."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.voxd.hook_prompt_text import PromptText
from punt_vox.voxd.voice_call.session_notes import SessionNotes

if TYPE_CHECKING:
    from punt_vox.voxd.hook_exchanges import Exchange
    from punt_vox.voxd.hook_snapshot import HookContextSnapshot

__all__ = ["SessionBlock"]


@final
class SessionBlock:
    """What the session was doing, taken from fields the hook snapshot holds.

    The block never carries the snapshot's last results, its gap report or its
    ordering fields: redaction ran before storage, and the rest is bookkeeping
    the agent has no use for. The open failure carries its message, clipped.
    """

    LIMIT: Final = 5_000  # bytes, UTF-8; its own budget, added to the base prompt.

    __slots__ = ("_notes",)
    _notes: SessionNotes

    def __new__(
        cls, snapshot: HookContextSnapshot, exchanges: tuple[Exchange, ...] = ()
    ) -> Self:
        """Take the fields of ``snapshot`` and its ``exchanges``, then fit them."""
        self = super().__new__(cls)
        self._notes = SessionNotes.from_snapshot(snapshot, exchanges).fitted(cls.LIMIT)
        return self

    @classmethod
    def from_snapshot(
        cls, snapshot: HookContextSnapshot, exchanges: tuple[Exchange, ...] = ()
    ) -> Self | None:
        """Return the block, or None when the session has nothing to continue.

        A goal, an open question, an open failure or an exchange is enough: a
        daemon that restarted mid-session has lost the goal but still holds the
        rest.
        """
        notes = (
            PromptText(snapshot["goal"]).words,
            snapshot["pending_decision"],
            snapshot["open_failure"],
            exchanges,
        )
        return cls(snapshot, exchanges) if any(notes) else None

    @property
    def goal(self) -> str:
        """Return the session's latest prompt, as the block carries it."""
        return self._notes.goal

    @property
    def reply(self) -> str:
        """Return the session's last reply as the block carries it; empty if none."""
        return self._notes.reply

    @property
    def decision(self) -> str:
        """Return the question as the block carries it; empty when cut or none."""
        return self._notes.decision

    @property
    def failed_tool(self) -> str:
        """Return the tool whose failure is still open; empty when none."""
        return self._notes.failed_tool

    def render(self) -> str:
        """Return the header and one JSON line, within ``LIMIT``."""
        return self._notes.text
