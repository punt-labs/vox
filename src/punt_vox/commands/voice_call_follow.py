"""Follow voxd's running voice call on one terminal line until it ends."""

from __future__ import annotations

import asyncio
import shutil
import signal
import sys
from typing import TYPE_CHECKING, Self, final

import typer

from punt_vox.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.commands.voice_call_detach import (
    STATUS_LOST_CODE,
    CallDetach,
    DetachSignalError,
    StopSignals,
)
from punt_vox.commands.voice_call_probe import CallProbe
from punt_vox.commands.voice_call_seal import SealWait

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from punt_vox.commands.voice_call_control import CallControl
    from punt_vox.commands.voice_call_status import CallStatusView

__all__ = ["CallFollower"]


@final
class CallFollower:
    """Show a started call's live status line; leave the call running if unwatched."""

    __slots__ = ("_control", "_poll_s")
    _control: CallControl
    _poll_s: float

    def __new__(cls, control: CallControl, poll_s: float) -> Self:
        """Follow through the ``call_*`` *control*, polling every *poll_s* seconds."""
        self = super().__new__(cls)
        self._control = control
        self._poll_s = poll_s
        return self

    def until_end(self, started: CallStatusView) -> CallStatusView:
        """Follow *started* to its end and return its last status.

        The call belongs to voxd, so leaving early never ends it: Ctrl-C,
        SIGTERM, SIGHUP and a lost status each print one line saying the call
        is still live and how to check or stop it.

        When the status is lost, voxd is asked once more where the call stands
        before anything is claimed about it.

        Raises:
            typer.Exit: Exit 130 on Ctrl-C, 128 plus the signal on SIGTERM or
                SIGHUP, and 3 when the status is lost and the call did not end.
        """
        detach = CallDetach(started.call_id)
        try:
            return self.run(StopSignals().guard(self._follow(started)))
        except KeyboardInterrupt:
            raise detach.interrupted() from None
        except DetachSignalError as error:
            raise detach.signalled(error) from None
        except (VoxdConnectionError, VoxdProtocolError):
            return self.probe(detach, "status lost", STATUS_LOST_CODE)

    def probe(self, detach: CallDetach, cause: str, code: int) -> CallStatusView:
        """Ask voxd once where the call stands, after *cause* cut off the view.

        Return the call's final status when it already ended; otherwise raise
        the exit that says what is known: still live, possibly live, gone, or
        voxd unreachable.

        Raises:
            typer.Exit: Exit *code* unless the call has ended.
        """
        return self.run(CallProbe(self._control).where(detach, cause, code))

    @staticmethod
    def run[T](work: Coroutine[object, object, T]) -> T:
        """Run *work* on a fresh event loop whose shutdown Ctrl-C cannot cut short.

        ``asyncio.run`` closes its loop with the default SIGINT handler back in
        place, so a second Ctrl-C during that close abandons the loop's own
        async-generator cleanup and leaves a coroutine never awaited. SIGINT is
        ignored for the close alone; during the work it still interrupts.
        """
        runner = asyncio.Runner()
        try:
            return runner.run(work)
        finally:
            previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
            try:
                runner.close()
            finally:
                signal.signal(signal.SIGINT, previous)

    @staticmethod
    def finish(view: CallStatusView) -> None:
        """Print the end-of-call report; a failed call exits 1.

        Raises:
            typer.Exit: Exit 1 when the call failed.
        """
        if sys.stdout.isatty():
            typer.echo("")
        for line in view.report():
            typer.echo(line)
        if view.failed:
            raise typer.Exit(1)

    async def _follow(self, view: CallStatusView) -> CallStatusView:
        """Poll ``call_status``, echoing the status line each time it changes.

        Following stops at this call's end, or when voxd reports a different
        call (another client started one after this one ended).
        """
        self._show(view.line())
        while view.running:
            await asyncio.sleep(self._poll_s)
            polled = await self._control.request("status")
            if polled.call_id != view.call_id:
                break
            if polled.line() != view.line():
                self._show(polled.line())
            view = polled
        return await SealWait.after_end().ended(self._control, view)

    def hang_up(self, call_id: str) -> CallStatusView:
        """Stop the named call and return its ended status."""
        try:
            ended = self.run(self._control.request("stop_scoped", call_id=call_id))
        except KeyboardInterrupt:
            typer.echo(
                "\nInterrupted while hanging up; the call may still be live:"
                " run `vox call status`.",
                err=True,
            )
            raise typer.Exit(130) from None
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            typer.echo(f"Could not hang up: {exc}; run `vox call status`.", err=True)
            raise typer.Exit(1) from None
        if ended.running:
            typer.echo(
                f"voxd still reports the call {ended.state}; run `vox call status`.",
                err=True,
            )
            raise typer.Exit(1)
        return ended

    @staticmethod
    def _show(line: str) -> None:
        """Rewrite the status line in place on a terminal, else print it.

        On a terminal the line is clipped to its width: a wrapped line would
        leave its first rows behind when the next one rewrites only the last.
        """
        if sys.stdout.isatty():
            width = shutil.get_terminal_size().columns - 1
            if len(line) > width:
                line = line[: max(width - 3, 0)] + "..."
            typer.echo(f"\r\x1b[K{line}", nl=False)
        else:
            typer.echo(line)
