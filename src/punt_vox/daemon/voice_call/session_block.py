"""The Claude Code session a call continues, as one block of the opening prompt."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.hook_prompt_text import PromptText
from punt_vox.daemon.voice_call.session_notes import SessionNotes
from punt_vox.daemon.voice_call.session_screen import WITHHELD

if TYPE_CHECKING:
    from punt_vox.daemon.hook_exchanges import Exchange
    from punt_vox.daemon.hook_snapshot import HookContextSnapshot

__all__ = ["SEED_BYTES", "SessionBlock"]

# The seed the system prompt carries: UTF-8 bytes, its own budget added to the base
# prompt. Measured on 2026-12-05 with live scripted calls to the provisioned agent
# (deepseek-v41-flash): seeds of 0.7, 2.6, 6.9, 15.3 and 30.1 KB (two calls each)
# all connected and answered from the seed, and the time from the caller's words
# to the agent's reply text stayed between 585 and 716 ms with no trend. The
# largest size measured, rounded down, is the limit; nothing above it was tried.
SEED_BYTES: Final = 30_000


@final
class SessionBlock:
    """The opening of a session call: the conversation's latest turns, whole.

    The newest exchanges that fit ``SEED_BYTES`` ride in the system prompt, newest
    first, so the agent can answer the first minute without a lookup; the rest of
    the conversation is behind the ``session_history`` tool. The block never
    carries the snapshot's last results, its gap report or its ordering fields.
    """

    __slots__ = ("_notes",)
    _notes: SessionNotes

    def __new__(
        cls, snapshot: HookContextSnapshot, exchanges: tuple[Exchange, ...] = ()
    ) -> Self:
        """Take the fields of ``snapshot`` and its ``exchanges``, then fit them."""
        self = super().__new__(cls)
        self._notes = SessionNotes.from_snapshot(snapshot, exchanges).fitted(SEED_BYTES)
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
    def focus(self) -> str:
        """Return what the person last asked, as the block carries it."""
        return self._unmarked(self._notes.focus)

    @property
    def reply(self) -> str:
        """Return the session's last reply as the block carries it; empty if none."""
        return self._unmarked(self._notes.reply)

    @property
    def decision(self) -> str:
        """Return the question as the block carries it; empty when cut or none."""
        return self._notes.decision

    @property
    def failed_tool(self) -> str:
        """Return the tool whose failure is still open; empty when none."""
        return self._notes.failed_tool

    @staticmethod
    def _unmarked(text: str) -> str:
        """Return ``text``, or nothing for the withheld marker: it is never spoken."""
        return "" if text == WITHHELD else text

    def render(self) -> str:
        """Return the header and one JSON line, within ``SEED_BYTES``."""
        return self._notes.text
