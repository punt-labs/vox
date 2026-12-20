"""How a call reaches its agent: the conversation opener, its trace and its notes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.voice_call.handoff_tool import HandoffTool

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractAsyncContextManager

    from punt_vox.daemon.voice_agent.contracts import SessionOptions
    from punt_vox.daemon.voice_agent.session import Conversation
    from punt_vox.daemon.voice_agent.trace import EventTrace
    from punt_vox.daemon.voice_call.handoff import Handoff

    type Opener = Callable[..., AbstractAsyncContextManager[Conversation]]

__all__ = ["AgentLink"]


@final
@dataclass(frozen=True, slots=True)
class AgentLink:
    """Open the call's conversation on the call's own trace, with its notes.

    The opener and the trace travel together so no conversation can be opened
    against a different trace than the one the call records its events in.
    ``notes`` is the one note tool for the call: the agent records into it
    through ``note_handoff`` and the call seals it when it ends.
    """

    opener: Opener
    trace: EventTrace
    notes: HandoffTool

    @classmethod
    def for_handoff(
        cls,
        opener: Opener,
        trace: EventTrace,
        handoff: Handoff | None,  # None: an unbriefed call takes no notes.
    ) -> Self:
        """Return the link whose notes collect into ``handoff``."""
        return cls(opener, trace, HandoffTool(handoff))

    def open(
        self, signed_url: str, options: SessionOptions
    ) -> AbstractAsyncContextManager[Conversation]:
        """Return the conversation at *signed_url*, traced to this call."""
        return self.opener(signed_url, options, trace=self.trace)
