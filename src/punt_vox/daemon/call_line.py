"""Whether a voice call is live, so chimes and speech can yield to it."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Protocol, Self, final

__all__ = ["Admission", "CallDroppedError", "CallLine", "RunningCall"]

logger = logging.getLogger(__name__)

DROPPED_BY_CALL = "voice_call"


class RunningCall(Protocol):
    """A call that knows whether it still owns the output."""

    @property
    def running(self) -> bool:
        """Return whether the call is still going."""
        ...


class CallDroppedError(Exception):
    """Direct play was dropped after it waited out a call, so nothing played."""


@final
class CallLine:
    """Hold the daemon's current call and answer whether it still runs.

    A chime or a sentence played over a call talks across the conversation,
    and one held until the call ends plays as noise after it. Each request is
    stamped with an :class:`Admission` when it arrives, and asks it again
    after any wait that precedes the audio: the request is dropped when a call
    is live then, or when a call started since it was admitted, because its
    moment has passed either way.
    """

    __slots__ = ("_active", "_calls", "_warned")
    _active: RunningCall | None  # None until the first call starts.
    _calls: int  # Calls attached so far; an Admission remembers this count.
    _warned: int  # The call count whose first drop was logged at WARNING.

    def __new__(cls) -> Self:
        """Create a line that has carried no call."""
        self = super().__new__(cls)
        self._active = None
        self._calls = 0
        self._warned = 0
        return self

    @property
    def live(self) -> bool:
        """Return whether the attached call is still running."""
        return self._active is not None and self._active.running

    def attach(self, active: RunningCall) -> None:
        """Make ``active`` the call this line reports on."""
        self._active = active
        self._calls += 1

    def admit(self) -> Admission:
        """Stamp a request arriving now with the calls the line has seen."""
        return Admission(self, self._calls)

    @staticmethod
    def declined_reply() -> dict[str, object]:
        """Return the terminal frame that tells a client its request was dropped."""
        return {"type": "done", "dropped": DROPPED_BY_CALL}

    def _reason(self, admitted: int) -> str:
        """Return why a request admitted at ``admitted`` is dropped, or empty."""
        if self.live:
            return "a voice call is live"
        if admitted != self._calls:
            return "a voice call began after it was admitted"
        return ""

    def refuses(self, admission: Admission, request: str) -> bool:
        """Return whether ``request``, admitted by ``admission``, is dropped.

        ``request`` names it in the log, such as ``chime done``. The first drop
        of each call is a WARNING, since a hook went quiet; the rest of that
        call's drops are INFO.
        """
        why = self._reason(admission.calls)
        if not why:
            return False
        level = logging.INFO if self._warned == self._calls else logging.WARNING
        self._warned = self._calls
        logger.log(level, "Dropped %s: %s (call %d)", request, why, self._calls)
        return True


@final
@dataclass(frozen=True, slots=True)
class Admission:
    """The call count and time at which a request arrived, and the line counting."""

    line: CallLine
    calls: int
    received_at: float = field(default_factory=time.monotonic)

    def remaining(self, within_s: float) -> float:
        """Return what is left of ``within_s`` seconds counted from receipt."""
        return max(0.0, within_s - (time.monotonic() - self.received_at))

    def declined(self, request: str) -> bool:
        """Return whether ``request`` must be dropped now, logging that it was."""
        return self.line.refuses(self, request)
