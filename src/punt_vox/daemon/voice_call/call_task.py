"""One call's task: its body, how it is ended, and what settles it once done."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.log_text import LogText
from punt_vox.daemon.voice_call.call_ending import CallEnding
from punt_vox.daemon.voice_call.call_log import CallLog

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

    from punt_vox.daemon.voice_call.call import Dial, VoiceAgentCall
    from punt_vox.daemon.voice_call.call_trace import CallTrace
    from punt_vox.daemon.voice_call.contracts import CallInput
    from punt_vox.daemon.voice_call.return_brief import ReturnBrief

__all__ = ["CallTask"]

logger = logging.getLogger(__name__)


@final
class CallTask:
    """Run one call as a task to its end and release what the call held.

    Constructing it starts the task, so it must happen on the daemon's loop.
    Whatever ends the task, :attr:`ending` says why and the call's end line
    and trace summary carry it.
    """

    @final
    @dataclass(frozen=True, slots=True)
    class Connect:
        """How the call reaches its agent: what plays meanwhile, and the dial."""

        hold_music: Callable[[], AbstractContextManager[None]]
        dial: Dial

    __slots__ = ("_audio", "_call", "_connect", "_ending", "_returning", "_trace")
    _call: VoiceAgentCall
    _audio: CallInput
    _trace: CallTrace
    _returning: ReturnBrief
    _connect: CallTask.Connect
    _ending: CallEnding

    def __new__(
        cls,
        call: VoiceAgentCall,
        audio: CallInput,
        trace: CallTrace,
        returning: ReturnBrief,
        connect: CallTask.Connect,
    ) -> Self:
        """Bind the call, its input, its trace and how it connects, and start it."""
        self = super().__new__(cls)
        self._call, self._audio, self._trace = call, audio, trace
        self._returning, self._connect = returning, connect
        task = asyncio.create_task(self._run())
        task.add_done_callback(self._finished)
        self._ending = CallEnding(call, task)
        return self

    @property
    def ending(self) -> CallEnding:
        """Return how the task is ended."""
        return self._ending

    async def _run(self) -> None:
        """Hold the call until it ends; a failure outside it is recorded and raised."""
        with CallLog(self._trace.path, self._ending.outcome):
            try:
                with self._connect.hold_music():
                    await self._call.run(
                        self._connect.dial,
                        self._returning.covered,
                        depart=partial(self._depart, self._returning),
                    )
            except Exception as exc:
                # Outside call.run nothing else reports a failure; a caller
                # waiting to connect would otherwise time out on a false message.
                self._call.mark_failed(LogText(exc).failure())
                raise
            finally:
                # The state is final here: after the play-out, after any
                # failure, and after a cancel became an ended call. The seal
                # runs whatever closing the input does.
                self._close_out()

    def _finished(self, task: asyncio.Task[None]) -> None:
        """End what the task left unfinished, then close the trace.

        A stop that cancels the task before its first step never enters
        :meth:`_run`, so none of its cleanup happens: the call is still
        "connecting", the microphone is still held, and no end line was
        logged. This callback is the only code that runs for such a task, so
        it ends the call itself; a task whose body ran already did all three.

        It also takes the task's exception, so asyncio never does. The status
        already carries the failure; this is the one log line for it, and
        reading the exception here keeps a task nobody awaits from reporting
        "exception was never retrieved" when it is collected.

        The trace stream closes whatever else fails here: nothing holds it
        after this callback, so a close skipped by a raising input close (a
        device that vanished) would leak the file handle for the daemon's
        life. The failure itself still propagates to asyncio's handler.
        """
        try:
            if task.cancelled():
                if self._call.outcome().state == "connecting":
                    with CallLog(self._trace.path, self._ending.outcome):
                        self._call.mark_ended()
                        self._close_out()
            elif (exc := task.exception()) is not None:
                logger.warning("Call task ended with %s", LogText(exc).failure())
        finally:
            self._trace.stream.close()

    def _close_out(self) -> None:
        """Seal the handoff, write the trace summary, then close the input.

        Neither raises, so the call's own error survives. A seal that fails is
        logged by exception type only, since its message may quote a note, and
        the handoff is sealed partial instead.
        """
        try:
            try:
                self._call.seal_handoff()
            except (ValueError, KeyError, OSError) as exc:
                logger.warning(
                    "Call handoff could not be sealed (%s)", type(exc).__name__
                )
                self._call.seal_handoff_failed()
            outcome = self._ending.outcome()
            detail = {"outcome": str(outcome), "reason": outcome.reason}
            try:
                self._trace.events.record("note", "call_end", detail)
            except (OSError, ValueError) as exc:  # A closed stream is a ValueError.
                logger.warning(
                    "Call trace summary not written (%s)", type(exc).__name__
                )
        finally:
            self._audio.close()

    @staticmethod
    async def _depart(returning: ReturnBrief, reported: dict[str, int]) -> None:
        try:
            await asyncio.to_thread(returning.depart, reported)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.warning("Call departure not saved (%s)", LogText(exc).failure())
