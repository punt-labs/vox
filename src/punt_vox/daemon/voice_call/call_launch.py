"""The ``CallLaunch`` interface -- what the call RPC handlers need from a launcher.

The handlers start, hand off and tear down calls through this interface, so they
never import the concrete launcher, which the daemon's composition root builds
from the production agent, trace directory and conversation opener.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from uuid import UUID

    from punt_vox.daemon.voice_call.active_call import ActiveCall

__all__ = ["CallLaunch"]


class CallLaunch(Protocol):
    """Start the daemon's voice calls and release the agent they share."""

    async def launch(self, call_id: UUID, msg: dict[str, object]) -> ActiveCall:
        """Start the call ``msg`` asks for and return its handle, else raise."""
        ...

    def stored_handoff(self, call_id: UUID) -> dict[str, object]:
        """Return the handoff a call left in its private file, or raise why not."""
        ...

    async def teardown(self) -> None:
        """Delete the agent registration once outstanding operations settle."""
        ...
