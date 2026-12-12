"""How one call's task is ended, and why: a stop, a time limit, the daemon."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.voxd.voice_call.call import VoiceAgentCall
    from punt_vox.voxd.voice_call.call_outcome import CallOutcome

__all__ = ["CallEnding"]


@final
class CallEnding:
    """The call's running task and the first reason the daemon gave to end it."""

    __slots__ = ("_call", "_reason", "_task")
    _call: VoiceAgentCall
    _task: asyncio.Task[None]
    _reason: str | None  # None until the daemon ends the call.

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

    async def cancel(self, reason: str) -> None:
        """End the call for *reason* and wait until the task is done."""
        self._note(reason)
        self._task.cancel()
        # The task's done callback has already logged any exception it ended
        # with, so this only waits for it to finish.
        await asyncio.gather(self._task, return_exceptions=True)

    def limit(self, seconds: float) -> None:
        """End the call after *seconds* if it is still running then."""
        timer = asyncio.get_running_loop().call_later(seconds, self._expire)
        self._task.add_done_callback(lambda _task: timer.cancel())

    def _expire(self) -> None:
        self._note("max-duration")
        self._task.cancel()

    def _note(self, reason: str) -> None:
        """Keep the first reason: it is what ended the call."""
        if self._reason is None:
            self._reason = reason
