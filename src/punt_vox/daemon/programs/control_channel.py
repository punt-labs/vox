"""The single-writer control channel -- the one place the active source is mutated.

``ControlChannel`` is a single-consumer command queue. Every mutation of the
active playback source -- user commands, automatic advances, and source
switches -- is posted as a :class:`ControlSignal` and drained one at a time by
exactly one consumer task that applies it to the current source, so two clients
firing ``next`` and ``stop`` at once can never interleave or apply against a
stale base. A command whose precondition no longer holds -- a lost race --
raises a :class:`GuardViolationError`; the consumer logs it at INFO and moves on
rather than dying, so one losing racer cannot take down the sole writer.
Creation never posts here: a finished track reaches playback only through the
catalog, read at the next pick.

A *non-guard* failure is a different animal: a plain ``ValueError`` from a
corrupt successor state, or any other unexpected exception, means a bug -- not a
race. The consumer never swallows it as a lost race; it surfaces at ERROR
through the ``serve`` guard, always sets ``changed`` first so the
playback loop never blocks forever on a half-applied command, and keeps the sole
writer alive.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.control_queue import ControlQueue
from punt_vox.daemon.programs.guard import GuardViolationError
from punt_vox.daemon.programs.selection_playback import SelectionPlayback
from punt_vox.daemon.programs.step_admission import StepAdmission

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.control_signal import ControlSignal
    from punt_vox.daemon.programs.playback_source import PlaybackSource

__all__ = ["ControlChannel"]

logger = logging.getLogger(__name__)


@final
class ControlChannel:
    """Serialize every source mutation through one consumer (single-writer).

    Playback only: no command here starts, stops or waits for creation.
    """

    __slots__ = (
        "_admission",
        "_changed",
        "_changes",
        "_interrupt",
        "_queue",
        "_source",
    )
    _source: PlaybackSource
    _admission: StepAdmission
    _queue: ControlQueue
    _changed: asyncio.Event
    _interrupt: asyncio.Event
    _changes: ChangeSignal | None

    def __new__(cls, source: PlaybackSource) -> Self:
        """Create a control channel."""
        self = super().__new__(cls)
        self._source = source
        # The channel keeps the admission it hands the queue, so it can say which
        # albums posted-but-unapplied switches will play.
        self._admission = StepAdmission()
        self._queue = ControlQueue(self._admission)
        self._changed = asyncio.Event()
        self._interrupt = asyncio.Event()
        self._changes = None
        return self

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the change signal the consumer fires after each applied command."""
        self._changes = changes

    @property
    def source(self) -> PlaybackSource:
        """Return the active source this channel is the sole writer to."""
        return self._source

    def backing_locators(self) -> frozenset[str]:
        """Return the albums the playing selection spans or a posted switch will play.

        A switch is posted before the writer applies it, so until then the
        source is still the old one; a remove landing in that window would
        delete what the switch is about to play.
        """
        source = self._source
        spanned: frozenset[str] = (
            source.selection.locators
            if isinstance(source, SelectionPlayback) and not source.is_off
            else frozenset()
        )
        return spanned | self._admission.pending_locators

    def apply_transport(self, action: Callable[[], None]) -> bool:
        """Apply and publish an in-place transport action on an active source.

        Return False for the idle source without running the action or emitting
        a change. For a playing source, run the action, emit a change, and
        return True. This changes suspension, not the
        source cursor, so no control signal is enqueued.
        """
        if self._queue.is_off(self._source):
            return False
        action()
        self._emit_change()
        return True

    def retarget(self, source: PlaybackSource) -> None:
        """Swap which source the sole writer animates (a switch, or idle on stop).

        Called only from inside an applied command (a switch on the consumer
        thread), so the swap is serialised with every other mutation -- the loop
        re-reads :attr:`source` after the writer wakes it and sees the new
        source, never one half-swapped.
        """
        self._source = source

    @property
    def changed(self) -> asyncio.Event:
        """Return the event set after each applied command (the loop races it)."""
        return self._changed

    @property
    def interrupt(self) -> asyncio.Event:
        """Return the event set when an interrupting command is applied."""
        return self._interrupt

    def post(self, signal: ControlSignal) -> bool:
        """Enqueue a command, or refuse a user step if the queue tail is off."""
        return self._queue.post(self._source, signal)

    async def serve(self) -> None:
        """Drain and apply commands forever -- the sole writer to the source."""
        while True:
            try:
                await self.apply_next()
            except Exception:
                logger.exception("control writer: unexpected error applying a command")

    async def apply_next(self) -> None:
        """Apply exactly one queued command, serializing all mutation."""
        signal = await self._queue.get()
        applied = False
        try:
            applied = self._apply_one(signal)
        finally:
            self._queue.task_done()
            # A command that declares ``interrupts`` but took no effect -- a lost
            # race or a next stalled at the last part -- must NOT fire the interrupt:
            # that would reload the current track from zero while the cursor
            # stayed put, a restart that sounds like a stutter.
            if applied and signal.interrupts:
                self._interrupt.set()
            # The wake is unconditional: even a raising apply must not leave the
            # playback loop blocked on ``changed``. The re-push rides the same
            # finally so a raising apply still re-projects the settled state.
            self._changed.set()
            self._emit_change()

    def _emit_change(self) -> None:
        """Fire the change signal so subscribers re-project the settled state."""
        if self._changes is not None:
            self._changes.emit()

    def _apply_one(self, signal: ControlSignal) -> bool:
        """Apply one command; return whether it took effect.

        ``False`` covers two no-effect outcomes that must not fire the interrupt:
        a lost race (a rejected guard, caught here) and a modelled no-op the
        command itself reports (a next stalled at the last part, a stale advance),
        which :meth:`ControlSignal.apply` signals by returning ``False``.
        """
        try:
            return signal.apply(self._source)
        except GuardViolationError:
            # A losing racer, not a bug -- log the source + signal for the trail.
            logger.info(
                "control signal rejected as a lost race on %s: %r",
                type(self._source).__name__,
                signal,
            )
            return False

    async def join(self) -> None:
        """Block until every posted command has been applied."""
        await self._queue.join()
