"""Leave a voice call running when ``vox call`` is stopped, and say so once."""

from __future__ import annotations

import asyncio
import signal
import sys
from typing import TYPE_CHECKING, Final, Self, final

import typer

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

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

    __slots__ = ("_arrived",)
    _arrived: signal.Signals | None  # None until a stop signal arrives.

    def __new__(cls) -> Self:
        """Start with no signal seen."""
        self = super().__new__(cls)
        self._arrived = None
        return self

    async def guard[T](self, work: Coroutine[object, object, T]) -> T:
        """Run *work*; a stop signal cancels it and raises :class:`DetachSignalError`.

        The loop's signal handlers are removed before this returns, so they are
        gone before the runner closes its loop.
        """
        loop = asyncio.get_running_loop()
        inner = asyncio.ensure_future(work)
        for sig in _STOP_SIGNALS:
            loop.add_signal_handler(sig, self._arrive, sig, inner.cancel)
        try:
            result = await inner
        except asyncio.CancelledError:
            if self._arrived is None:
                raise
            raise DetachSignalError(self._arrived) from None
        finally:
            for sig in _STOP_SIGNALS:
                loop.remove_signal_handler(sig)
        if self._arrived is not None:
            raise DetachSignalError(self._arrived)
        return result

    def _arrive(self, sig: signal.Signals, cancel_work: Callable[[], object]) -> None:
        """Keep the first stop signal and cancel the work it interrupts."""
        if self._arrived is None:
            self._arrived = sig
        cancel_work()


@final
class CallDetach:
    """What ``vox call`` says when it leaves a call it was placing or following.

    The call belongs to voxd, so ``vox call`` exiting by signal or by losing
    voxd's status does not end it. Each method prints the one line that says
    where the call stands and returns the exit to raise.
    """

    __slots__ = ("_call_id",)
    _call_id: str

    def __new__(cls, call_id: str) -> Self:
        """Bind the call this invocation was placing or following."""
        self = super().__new__(cls)
        self._call_id = call_id
        return self

    @property
    def call_id(self) -> str:
        """Return the call's ID, as echoed when it was placed."""
        return self._call_id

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
        """Say the call is gone: with voxd unreachable, no call is running."""
        return self._say(
            f"vox call exited: {cause}; voxd is unreachable, so call"
            f" {self._call_id} is gone",
            code,
        )

    def gone(self, cause: str, code: int) -> typer.Exit:
        """Say voxd no longer reports the call, and return the exit to raise."""
        return self._say(
            f"vox call exited ({cause}); voxd does not report call"
            f" {self._call_id} as running",
            code,
        )

    def interrupted(self) -> typer.Exit:
        """Leave after a Ctrl-C."""
        return self.leave("interrupted", _SIGINT_CODE)

    def signalled(self, error: DetachSignalError) -> typer.Exit:
        """Leave after SIGTERM or SIGHUP, with the shell's 128 + signal status."""
        return self.leave(error.arrived.name, 128 + error.arrived)

    @staticmethod
    def _say(line: str, code: int) -> typer.Exit:
        # A terminal is mid-way through a rewritten status line: start clean.
        lead = "\r\x1b[K" if sys.stdout.isatty() else ""
        typer.echo(f"{lead}{line}", err=True)
        return typer.Exit(code)
