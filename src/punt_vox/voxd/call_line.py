"""Whether a voice call is live, so chimes and speech can yield to it."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.voxd.voice_call.active_call import ActiveCall

__all__ = ["CallLine"]

logger = logging.getLogger(__name__)


@final
class CallLine:
    """Hold the daemon's current call and answer whether it still runs.

    A chime or a sentence played over a call talks across the conversation,
    and one held until the call ends plays as noise after it. The handlers
    that would play either ask :meth:`declines` and drop the request.
    """

    __slots__ = ("_active",)
    _active: ActiveCall | None  # None until the first call starts.

    def __new__(cls) -> Self:
        """Create a line that has carried no call."""
        self = super().__new__(cls)
        self._active = None
        return self

    @property
    def live(self) -> bool:
        """Return whether the attached call is still running."""
        return self._active is not None and self._active.running

    def attach(self, active: ActiveCall) -> None:
        """Make ``active`` the call this line reports on."""
        self._active = active

    def declines(self, kind: str, detail: str) -> bool:
        """Return whether a ``kind`` request must be dropped, logging that it was."""
        if not self.live:
            return False
        logger.info("Dropped %s %s: a voice call is live", kind, detail)
        return True
