"""The body of one call's task, and what settles it once the task is done."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.log_text import LogText
from punt_vox.voxd.voice_call.call_log import CallLog

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

    from punt_vox.voxd.voice_call.call import Dial, VoiceAgentCall
    from punt_vox.voxd.voice_call.call_trace import CallTrace
    from punt_vox.voxd.voice_call.contracts import CallInput
    from punt_vox.voxd.voice_call.return_brief import ReturnBrief

__all__ = ["CallTask"]

logger = logging.getLogger(__name__)


@final
class CallTask:
    """Run one call to its end and release what the call held."""

    __slots__ = (
        "_audio",
        "_call",
        "_dial",
        "_hold_music",
        "_returning",
        "_trace",
    )
    _call: VoiceAgentCall
    _audio: CallInput
    _trace: CallTrace
    _returning: ReturnBrief
    _hold_music: Callable[[], AbstractContextManager[None]]
    _dial: Dial

    def __new__(
        cls,
        call: VoiceAgentCall,
        audio: CallInput,
        trace: CallTrace,
        returning: ReturnBrief,
        *,
        hold_music: Callable[[], AbstractContextManager[None]],
        dial: Dial,
    ) -> Self:
        """Bind the call, its input, its trace and how it dials."""
        self = super().__new__(cls)
        self._call, self._audio, self._trace = call, audio, trace
        self._returning, self._hold_music = returning, hold_music
        self._dial = dial
        return self

    async def run(self) -> None:
        """Hold the call until it ends; a failure outside it is recorded and raised."""
        with CallLog(self._trace.path, self._call.outcome):
            try:
                with self._hold_music():
                    await self._call.run(
                        self._dial, self._returning.covered, depart=self._depart
                    )
            except Exception as exc:
                # Outside call.run nothing else reports a failure; a caller
                # waiting to connect would otherwise time out on a false message.
                self._call.mark_failed(LogText.failure(exc))
                raise
            finally:
                # The state is final here: after the play-out, after any
                # failure, and after a cancel became an ended call. The seal
                # runs whatever closing the input does.
                try:
                    self._seal()
                finally:
                    self._audio.close()

    def finished(self, task: asyncio.Task[None]) -> None:
        """End what the task left unfinished, then close the trace.

        A stop that cancels the task before its first step never enters
        :meth:`run`, so none of its cleanup happens: the call is still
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
                    with CallLog(self._trace.path, self._call.outcome):
                        self._call.mark_ended()
                        try:
                            self._seal()
                        finally:
                            self._audio.close()
            elif (exc := task.exception()) is not None:
                logger.warning("Call task ended with %s", LogText.failure(exc))
        finally:
            self._trace.stream.close()

    def _seal(self) -> None:
        """Seal the handoff without raising, so the call's own error survives.

        A seal that fails is logged by exception type only, since its message
        may quote a note, and the handoff is sealed partial instead.
        """
        try:
            self._call.seal_handoff()
        except (ValueError, KeyError, OSError) as exc:  # Never replace the original.
            logger.warning("Call handoff could not be sealed (%s)", type(exc).__name__)
            self._call.seal_handoff_failed()

    async def _depart(self, reported: dict[str, int]) -> None:
        try:
            await asyncio.to_thread(self._returning.depart, reported)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.warning("Call departure not saved (%s)", LogText.failure(exc))
