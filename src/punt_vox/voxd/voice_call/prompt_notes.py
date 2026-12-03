"""What a call's prompt carries beyond the workers: persona, session, brief."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.voice_call.seed_text import SeedText

if TYPE_CHECKING:
    from punt_vox.voxd.voice_call.brief import CallBrief
    from punt_vox.voxd.voice_call.session_block import SessionBlock

__all__ = ["PromptNotes"]


@final
class PromptNotes:
    """The session block and the brief's notes, with the persona they select."""

    __slots__ = ("_brief", "_session")
    _brief: CallBrief | None  # None: an unbriefed call, delegating as always.
    _session: SessionBlock | None  # None: a fresh call, not a session's.

    def __new__(cls, brief: CallBrief | None, session: SessionBlock | None) -> Self:
        """Bind the brief and the session of one call."""
        self = super().__new__(cls)
        self._brief = brief
        self._session = session
        return self

    def role(self) -> str:
        """Return the persona: the session's own, or Vox's on a fresh call."""
        return SeedText.ROLE if self._session is None else SeedText.SESSION_ROLE

    def persona_excess(self) -> int:
        """Return the bytes the persona adds over the fresh role's."""
        return len(self.role().encode()) - len(SeedText.ROLE.encode())

    def session_bytes(self) -> int:
        """Return the size of the session block, which has its own budget."""
        return len(self._session_text().encode())

    def text(self) -> str:
        """Return the session block and the brief's notes; empty for neither."""
        return "\n".join(
            filter(None, (self._session_text(), SeedText.notes(self._brief)))
        )

    def _session_text(self) -> str:
        return "" if self._session is None else self._session.render()
