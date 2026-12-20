"""How one call's task is ended, and why: a stop, a time limit, the daemon."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.call import VoiceAgentCall
    from punt_vox.daemon.voice_call.call_outcome import CallOutcome
    from punt_vox.daemon.voice_call.end_reason import EndReason

__all__ = ["CallEnding"]

# These end a call that nobody asked to cut short, so they leave one that is
# already winding down alone: its last reply plays out and its departure is
# saved. A stop is the caller's word and cuts the play-out short.
_SPARES_WINDING_DOWN: Final = frozenset({"max-duration", "daemon-shutdown"})


@final
class CallEnding:
    """The call's running task and the reason the daemon ended it, if it did."""

    __slots__ = ("_call", "_reason", "_task")
    _call: VoiceAgentCall
    _task: asyncio.Task[None]
    _reason: EndReason | None  # None until a cancel takes effect.

    def __new__(cls, call: VoiceAgentCall, task: asyncio.Task[None]) -> Self:
        """Bind the call and the task that runs it."""
        self = super().__new__(cls)
        self._call, self._task, self._reason = call, task, None
        return self

    @property
    def running(self) -> bool:
        """Return whether the call still owns its resources."""
        return not self._task.done()

    @property
    def task(self) -> asyncio.Task[None]:
        """Return the task, for a caller that waits on it beside something else."""
        return self._task

    def outcome(self) -> CallOutcome:
        """Return the call's outcome, with why the daemon ended it if it did."""
        return replace(self._call.outcome(), reason=self._reason)

    async def cancel(self, reason: EndReason) -> None:
        """End the call for *reason* if that still can, and wait for the task."""
        self._interrupt(reason)
        # The task's done callback has already logged any exception it ended
        # with, so this only waits for it to finish.
        await asyncio.gather(self._task, return_exceptions=True)

    def limit(self, seconds: float) -> None:
        """End the call after *seconds* if it is still running then."""
        timer = asyncio.get_running_loop().call_later(seconds, self._expire)
        self._task.add_done_callback(lambda _task: timer.cancel())

    def _expire(self) -> None:
        self._interrupt("max-duration")

    def _interrupt(self, reason: EndReason) -> None:
        """Cancel the task for *reason*, recording it only if the cancel counts.

        A call that is done or already being cancelled is ending for a reason
        that is not this one, and so is one that is already final (failed, or
        ended and releasing its speaker and departure): cancelling it would
        interrupt that cleanup and name this reason falsely. A call whose peer
        closed is also left alone when *reason* spares it. A connect timeout
        is the exception to the final-state rule: the call is marked failed
        for never connecting just before it is cancelled.
        """
        if self.declines(reason):
            return
        self._reason = reason
        if reason in _SPARES_WINDING_DOWN:
            # The limit or the daemon, not the agent, ended a call the agent
            # only said it would end: crediting the agent would seal the
            # handoff complete.
            self._call.cut_short()
        self._task.cancel()

    def declines(self, reason: EndReason) -> bool:
        """Return whether a cancel for *reason* no longer counts."""
        return self._task.done() or self._reason is not None or self._spares(reason)

    def _spares(self, reason: EndReason) -> bool:
        """Return whether the call is better left alone than cancelled for *reason*."""
        if reason == "connect-timeout":
            return False
        is_final = self._call.outcome().state not in {"connecting", "live"}
        return is_final or (
            reason in _SPARES_WINDING_DOWN and self._call.is_winding_down()
        )
