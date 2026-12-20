"""The call's tools that answer the caller without touching a worker."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, final

from punt_vox.daemon.voice_call.handoff_tool import HandoffTool
from punt_vox.daemon.voice_call.lookup.tools import ResearchTools
from punt_vox.daemon.voice_call.session_history import NO_HISTORY, SessionHistory

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from punt_vox.daemon.voice_call.tool_answer import Request

__all__ = ["CallerTools"]


def _no_notes() -> HandoffTool:
    """Return the note tool of an unbriefed call, which takes no notes."""
    return HandoffTool(None)


@final
@dataclass(frozen=True, slots=True)
class CallerTools:
    """Research, handoff notes and the session's history, for one call.

    Each defaults to the call that lacks it: no search or docs set up, an
    unbriefed call that takes no notes, a call with no earlier session.
    """

    research: ResearchTools = field(default_factory=ResearchTools)
    notes: HandoffTool = field(default_factory=_no_notes)
    history: SessionHistory = NO_HISTORY

    def operations(
        self,
    ) -> dict[str, Callable[[dict[str, object]], Awaitable[object]]]:
        """Return the tool name to handler entries these tools answer."""
        return {
            "search_web": self.research.search_web,
            "read_docs": self.research.read_docs,
            "note_handoff": self.notes.record,
            "session_history": self.history.run,
        }

    def retired(self) -> list[str]:
        """Return, once, the result-cache keys of notes a later note replaced."""
        return self.notes.take_retired()

    def request(self, name: str, resolved: dict[str, object]) -> Request:
        """Return the result-cache identity of a request, as the notes key it."""
        return self.notes.identity(name, resolved), resolved
