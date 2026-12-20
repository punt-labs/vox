"""Leave a voice call running when ``vox call`` is stopped, and say so once."""

from __future__ import annotations

import asyncio
import signal
import sys
from typing import TYPE_CHECKING, Final, Self, final

import typer

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from punt_vox.cli.commands.voice_call_status import CallStatusView

__all__ = ["STATUS_LOST_CODE", "CallDetach", "DetachSignalError", "StopSignals"]

# SIGINT is Python's own KeyboardInterrupt, which the runner turns into a cancel.
_STOP_SIGNALS: Final = (signal.SIGTERM, signal.SIGHUP)
_SIGINT_CODE: Final = 128 + signal.SIGINT
STATUS_LOST_CODE: Final = 3  # Distinct from 1, a call that failed.
_VERBS: Final = "`vox call status` to check it, `vox call stop` to end it"


class DetachSignalError(Exception):
    """A signal asked this ``vox call`` to exit; its one argument is the signal."""

    @property
    def arrived(self) -> signal.Signals:
        """Return the signal that arrived."""
        return signal.Signals(self.args[0])


@final
class StopSignals:
    """Turn SIGTERM and SIGHUP into :class:`DetachSignalError` for one coroutine.

    The handlers belong to the event loop and only cancel the guarded work, so
    no other task or callback can swallow the signal; the error is raised once
    the cancellation has unwound. A stopped ``vox call`` then leaves the way a
    Ctrl-C does, instead of dying mid-line with the call's state unsaid.
    """

    __slots__ = ("_arrived", "_cancel_current")
    _arrived: signal.Signals | None  # None until a stop signal arrives.
    _cancel_current: Callable[[], object] | None  # Cancels the work a signal ends.

    def __new__(cls) -> Self:
        """Start with no signal seen."""
        self = super().__new__(cls)
        self._arrived = None
        self._cancel_current = None
        return self

    @property
    def arrived(self) -> signal.Signals | None:
        """Return the first stop signal that arrived, if any."""
        return self._arrived

    async def guard[T](
        self,
        work: Coroutine[object, object, T],
        recover: Callable[[DetachSignalError], Coroutine[object, object, T]]
        | None = None,
    ) -> T:
        """Run *work*; a stop signal cancels it and raises :class:`DetachSignalError`.

        With *recover*, the first signal instead runs ``recover(error)`` and
        returns its result, under the same handlers: a second signal cancels
        the recovery, and no signal lands where nothing handles it. The
        loop's signal handlers are removed before this returns, so they are
        gone before the runner closes its loop.
        """
        loop = asyncio.get_running_loop()
        task = asyncio.ensure_future(work)
        self._cancel_current = task.cancel
        for sig in _STOP_SIGNALS:
            loop.add_signal_handler(sig, self._arrive, sig)
        try:
            try:
                return await self._until_done(task)
            except DetachSignalError as error:
                if recover is None:
                    raise
                recovery = asyncio.ensure_future(recover(error))
                self._cancel_current = recovery.cancel
                return await recovery
        finally:
            for sig in _STOP_SIGNALS:
                loop.remove_signal_handler(sig)

    async def _until_done[T](self, task: asyncio.Future[T]) -> T:
        """Return *task*'s result, or raise :class:`DetachSignalError` if cut off."""
        try:
            result = await task
        except asyncio.CancelledError:
            if self._arrived is None:
                raise
            raise DetachSignalError(self._arrived) from None
        if self._arrived is not None:
            raise DetachSignalError(self._arrived)
        return result

    def _arrive(self, sig: signal.Signals) -> None:
        """Keep the first stop signal and cancel the work it interrupts."""
        if self._arrived is None:
            self._arrived = sig
        if self._cancel_current is not None:
            self._cancel_current()


@final
class CallDetach:
    """What ``vox call`` says when it leaves a call it was placing or following.

    The call belongs to voxd, so ``vox call`` exiting by signal or by losing
    voxd's status does not end it. Each method prints the one line that says
    where the call stands and returns the exit to raise.
    """

    __slots__ = ("_call_id", "_last", "_placing")
    _call_id: str
    _placing: bool  # True until voxd has answered the start request.
    _last: CallStatusView | None  # None until a status has been read.

    def __new__(cls, call_id: str, *, placing: bool = False) -> Self:
        """Bind the call this invocation was placing or following."""
        self = super().__new__(cls)
        self._call_id = call_id
        self._placing = placing
        self._last = None
        return self

    @property
    def call_id(self) -> str:
        """Return the call's ID, as echoed when it was placed."""
        return self._call_id

    @property
    def placing(self) -> bool:
        """Return whether voxd has yet to answer the start request."""
        return self._placing

    @property
    def last_end(self) -> CallStatusView | None:
        """Return the last status read when it was final, else None."""
        last = self._last
        return None if last is None or last.running else last

    def placed(self, view: CallStatusView) -> None:
        """Note that voxd answered the start request with *view*."""
        self._placing = False
        self._last = view

    def saw(self, view: CallStatusView) -> None:
        """Keep *view*, the latest status read of this call."""
        self._last = view

    def leave(self, cause: str, code: int) -> typer.Exit:
        """Say the call is live, and return the exit to raise."""
        return self._say(
            f"vox call exited ({cause}); call {self._call_id} is still live in"
            f" voxd: {_VERBS}",
            code,
        )

    def unsure(self, cause: str, code: int) -> typer.Exit:
        """Say the call may be live: voxd answered, but not with its status."""
        return self._say(
            f"vox call exited: {cause}; the call may still be live (call"
            f" {self._call_id}): {_VERBS}",
            code,
        )

    def unreachable(self, cause: str, code: int) -> typer.Exit:
        """Say voxd refuses connections, which leaves the call's fate unknown.

        voxd stopping closes its port while the call it was ending still winds
        down, so a refusal does not prove the call is gone.
        """
        return self._say(
            f"vox call exited: {cause}; voxd is unreachable, so this cannot tell"
            f" what became of call {self._call_id}: run `vox call status` once voxd"
            " is back",
            code,
        )

    def unavailable(self, cause: str, code: int) -> typer.Exit:
        """Say the call may be live: the status read failed on a live connection."""
        return self._say(
            f"vox call exited ({cause}); voxd status unavailable; the call may"
            f" still be live (call {self._call_id}): {_VERBS}",
            code,
        )

    def absent(
        self, cause: str, code: int, *, other_running: bool = False
    ) -> typer.Exit:
        """Say what a status that names another call, or none, lets this claim.

        Once voxd has answered the start, a status without this call means it
        is no longer reported. While the start is unanswered, voxd may not
        have registered the call yet, so that status says nothing about it.
        When *other_running*, another call is the running one, and ``vox call
        stop`` would end that call: no stop is advised.
        """
        if other_running:
            return self._say(
                f"vox call exited ({cause}); call {self._call_id} is not the"
                " current call: voxd reports another call as running;"
                " `vox call status` shows it",
                code,
            )
        if self._placing:
            return self._say(
                f"vox call exited ({cause}); call {self._call_id} was being placed"
                f" when this CLI exited; {_VERBS}",
                code,
            )
        return self._say(
            f"vox call exited ({cause}); voxd does not report call"
            f" {self._call_id} as running",
            code,
        )

    def recovery_interrupted(self, error: DetachSignalError | None) -> typer.Exit:
        """Leave when a signal arrived during the one status read after a detach.

        *error* is the signal, or None for a Ctrl-C.
        """
        if error is None:
            return self.unsure("interrupted", _SIGINT_CODE)
        return self.unsure(error.arrived.name, 128 + error.arrived)

    def interrupted(self) -> typer.Exit:
        """Leave after a Ctrl-C."""
        return self._depart("interrupted", _SIGINT_CODE)

    def signalled(self, error: DetachSignalError) -> typer.Exit:
        """Leave after SIGTERM or SIGHUP, with the shell's 128 + signal status."""
        return self._depart(error.arrived.name, 128 + error.arrived)

    def _depart(self, cause: str, code: int) -> typer.Exit:
        """Leave claiming live only when a live status was actually read."""
        last = self._last
        if last is not None and last.running:
            return self.leave(cause, code)
        return self._say(
            f"vox call exited ({cause}); call {self._call_id} status unknown: {_VERBS}",
            code,
        )

    @staticmethod
    def _say(line: str, code: int) -> typer.Exit:
        # A terminal is mid-way through a rewritten status line: start clean.
        lead = "\r\x1b[K" if sys.stdout.isatty() else ""
        typer.echo(f"{lead}{line}", err=True)
        return typer.Exit(code)
