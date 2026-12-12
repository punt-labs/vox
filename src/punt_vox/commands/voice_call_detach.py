"""Leave a voice call running when ``vox call`` is stopped, and say so once."""

from __future__ import annotations

import signal
import sys
from typing import TYPE_CHECKING, Final, Self, final

import typer

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import FrameType, TracebackType

    type _Handler = (
        Callable[[int, FrameType | None], None] | int | signal.Handlers | None
    )

__all__ = ["CallDetach", "DetachSignalError", "StopSignals"]

# SIGINT is Python's own KeyboardInterrupt, which the follower handles itself.
_STOP_SIGNALS: Final = (signal.SIGTERM, signal.SIGHUP)
_SIGINT_CODE: Final = 128 + signal.SIGINT


class DetachSignalError(Exception):
    """A signal asked this ``vox call`` to exit; its one argument is the signal."""

    @property
    def arrived(self) -> signal.Signals:
        """Return the signal that arrived."""
        return signal.Signals(self.args[0])


@final
class StopSignals:
    """While active, SIGTERM and SIGHUP raise :class:`DetachSignalError`.

    A stopped ``vox call`` then leaves the way a Ctrl-C does, instead of dying
    mid-line with the call's state unsaid.
    """

    __slots__ = ("_previous",)
    _previous: dict[signal.Signals, _Handler]

    def __new__(cls) -> Self:
        """Start with no handlers replaced."""
        self = super().__new__(cls)
        self._previous = {}
        return self

    def __enter__(self) -> Self:
        """Raise :class:`DetachSignalError` on a stop signal until the block ends."""
        for sig in _STOP_SIGNALS:
            self._previous[sig] = signal.signal(sig, self._raise)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Put the signal handlers back."""
        for sig, previous in self._previous.items():
            signal.signal(sig, previous)
        self._previous.clear()

    @staticmethod
    def _raise(signum: int, _frame: FrameType | None) -> None:
        raise DetachSignalError(signum)


@final
class CallDetach:
    """What ``vox call`` says when it leaves a call that is still live.

    The call belongs to voxd, so ``vox call`` exiting by signal or by losing
    voxd's status does not end it; :meth:`leave` prints the one line that says
    where the call stands.
    """

    __slots__ = ("_call_id",)
    _call_id: str

    def __new__(cls, call_id: str) -> Self:
        """Bind the call this invocation was following."""
        self = super().__new__(cls)
        self._call_id = call_id
        return self

    def leave(self, cause: str, code: int) -> typer.Exit:
        """Print the one line saying the call is live, and return the exit to raise."""
        # A terminal is mid-way through a rewritten status line: start clean.
        lead = "\r\x1b[K" if sys.stdout.isatty() else ""
        typer.echo(
            f"{lead}vox call exited ({cause}); call {self._call_id} is still live in"
            " voxd: `vox call status` to rejoin, `vox call stop` to end it",
            err=True,
        )
        return typer.Exit(code)

    def interrupted(self) -> typer.Exit:
        """Leave after a Ctrl-C."""
        return self.leave("interrupted", _SIGINT_CODE)

    def signalled(self, error: DetachSignalError) -> typer.Exit:
        """Leave after SIGTERM or SIGHUP, with the shell's 128 + signal status."""
        return self.leave(error.arrived.name, 128 + error.arrived)
