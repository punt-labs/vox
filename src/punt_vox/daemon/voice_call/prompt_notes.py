"""What a call's prompt carries beyond the workers: persona, session, brief."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.voice_call.seed_text import SeedText

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.brief import CallBrief
    from punt_vox.daemon.voice_call.session_block import SessionBlock

__all__ = ["PromptNotes"]


@final
class PromptNotes:
    """The session block and the brief's notes, with the persona they select."""

    __slots__ = ("_role", "_session_bytes", "_text")
    _role: str  # The session's persona, or Vox's on a fresh call.
    _session_bytes: int  # The session block alone: it has its own budget.
    _text: str  # The session block then the brief's notes; empty for neither.

    def __new__(cls, brief: CallBrief | None, session: SessionBlock | None) -> Self:
        """Bind the brief and the session of one call."""
        self = super().__new__(cls)
        block = "" if session is None else session.render()
        self._role = SeedText.ROLE if session is None else SeedText.SESSION_ROLE
        self._session_bytes = len(block.encode())
        self._text = "\n".join(filter(None, (block, cls._brief_notes(brief))))
        return self

    @staticmethod
    def _brief_notes(brief: CallBrief | None) -> str:
        """Return the clarification and the quoted notes; nothing for no brief."""
        if brief is None:
            return ""
        return f"{SeedText.CLARIFY}\n{brief.render()}"

    def role(self) -> str:
        """Return the persona: the session's own, or Vox's on a fresh call."""
        return self._role

    def persona_excess(self) -> int:
        """Return the bytes the persona adds over the fresh role's."""
        return len(self._role.encode()) - len(SeedText.ROLE.encode())

    def session_bytes(self) -> int:
        """Return the size of the session block, which has its own budget."""
        return self._session_bytes

    def budget(self, base: int) -> int:
        """Return ``base`` plus the room the notes and the persona need."""
        return base + len(self._text.encode()) + self.persona_excess()

    def cap(self, total: int) -> int:
        """Return ``total`` plus the session block's own budget and the persona's."""
        return total + self._session_bytes + self.persona_excess()

    def text(self) -> str:
        """Return the session block and the brief's notes; empty for neither."""
        return self._text
