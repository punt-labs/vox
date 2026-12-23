"""One ``vox call``: place the call, follow it, and say where it stands if left."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

import typer

from punt_vox.cli.commands.voice_call_brief_guard import BriefGuard
from punt_vox.cli.commands.voice_call_context import ContextNotice
from punt_vox.cli.commands.voice_call_departure import Departure
from punt_vox.cli.commands.voice_call_detach import (
    CallDetach,
    DetachSignalError,
    StopSignals,
)
from punt_vox.cli.commands.voice_call_follow import CallFollower
from punt_vox.cli.commands.voice_call_probe import CallProbe
from punt_vox.cli.commands.voice_call_seal import SealWait
from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdHandshakeRejectedError,
    VoxdProtocolError,
    VoxdRefusedError,
    VoxdRejectionError,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.cli.commands.voice_call_control import CallControl
    from punt_vox.cli.commands.voice_call_status import CallStatusView

__all__ = ["CallPlacement"]

type _Placed = tuple[CallStatusView, CallStatusView | None]

# These prove voxd never took the call; any other failure of the start request
# is a lost reply to a call voxd may be running.
_NOT_TAKEN = (VoxdRefusedError, VoxdHandshakeRejectedError, VoxdRejectionError)


@final
class CallPlacement:
    """Run one invocation's start request and follow under a single stop guard.

    One guard and one event loop span the start request, the follow, the
    notices between them and the one status probe that says where a left call
    stands, so no signal lands where nothing handles it. The call belongs to
    voxd: leaving it never ends it, except that Ctrl-C while the call is still
    being placed hangs it up.
    """

    __slots__ = ("_control", "_detach", "_follower", "_signals")
    _control: CallControl
    _detach: CallDetach
    _follower: CallFollower
    _signals: StopSignals

    def __new__(
        cls, control: CallControl, follower: CallFollower, call_id: str
    ) -> Self:
        """Place and follow the call named *call_id*, echoed before voxd is asked."""
        self = super().__new__(cls)
        self._control = control
        self._follower = follower
        self._detach = CallDetach(call_id, placing=True)
        self._signals = StopSignals()
        return self

    def run(self, fields: dict[str, object], notice: str) -> None:
        """Place the call with *fields*, follow it to its end and report it.

        Raises:
            typer.Exit: When the call failed, was left, or could not be placed.
        """
        guard = BriefGuard(fields)
        work = self._place_and_follow(fields, guard, notice)
        try:
            started, ended = CallFollower.run(self._signals.guard(work, self._left))
        except KeyboardInterrupt:
            self._interrupted()
        except DetachSignalError as error:
            self._signalled(error)
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            typer.echo(f"Call unavailable: {exc}", err=True)
            raise typer.Exit(1) from exc
        else:
            self._conclude(started, ended, guard)

    async def _place_and_follow(
        self, fields: dict[str, object], guard: BriefGuard, notice: str
    ) -> _Placed:
        """Return the accepted start and the call's end; None when not followed."""
        started = await self._started(fields)
        self._detach.placed(started)
        if started.failed or guard.is_unbriefed(started):
            return started, None
        notices = "\n".join(filter(None, (ContextNotice.of(fields, started), notice)))
        if notices:
            typer.echo(notices)
        return started, await self._followed(started)

    async def _started(self, fields: dict[str, object]) -> CallStatusView:
        """Return voxd's answer to the start request.

        A refused connection or a typed rejection means voxd never took the
        call. Any other failure leaves a lost reply: voxd may have registered
        the call first, so ask once where it stands.
        """
        try:
            return await self._control.request(
                "start_scoped", **fields, call_id=self._detach.call_id
            )
        except _NOT_TAKEN:
            raise
        except (VoxdConnectionError, VoxdProtocolError):
            return await self._probe(Departure.status_lost("start reply lost"))

    async def _followed(self, started: CallStatusView) -> CallStatusView:
        """Follow the call to its end; when its status is lost, ask voxd once.

        The end a probe finds gets the same bounded wait for its handoff to
        seal as an end the follow itself saw.
        """
        try:
            return await self._follower.follow(started, self._detach)
        except (VoxdConnectionError, VoxdProtocolError):
            # Asked under the guard that spans the whole invocation.
            ended = self._detach.last_end
            if ended is None:
                ended = await self._probe(Departure.status_lost("status lost"))
            try:
                return await SealWait.after_end().ended(self._control, ended)
            except (VoxdConnectionError, VoxdProtocolError):
                return ended  # The call ended; its report shows the handoff as read.

    async def _left(self, error: DetachSignalError) -> _Placed:
        """Handle the first stop signal: probe a call still being placed.

        A call that was being followed is left to voxd as it stands, and the
        signal goes on to the caller.
        """
        if not self._detach.placing:
            raise error
        departure = Departure.signalled(error.arrived)
        ended = await self._probe(departure)
        self._follower.finish(ended)
        raise typer.Exit(departure.code)

    async def _probe(self, departure: Departure) -> CallStatusView:
        """Ask voxd once where the call stands; a signal during it is still said."""
        try:
            return await CallProbe(self._control, self._detach).where(departure)
        except (asyncio.CancelledError, DetachSignalError, KeyboardInterrupt) as again:
            if isinstance(again, DetachSignalError):
                raise self._detach.recovery_interrupted(again) from None
            arrived = self._signals.arrived
            raise self._detach.recovery_interrupted(
                None if arrived is None else DetachSignalError(arrived)
            ) from None

    def _conclude(
        self, started: CallStatusView, ended: CallStatusView | None, guard: BriefGuard
    ) -> None:
        """Report the outcome; a brief voxd ignored hangs the call up."""
        if started.failed:
            typer.echo("Call unavailable", err=True)
            self._follower.finish(started)
        elif ended is None:
            # An old voxd ignores a brief: never a call the session waits on for
            # answers that cannot come.
            guard.announce()
            self._follower.finish(self._follower.hang_up(self._detach.call_id))
            raise typer.Exit(1)
        else:
            self._follower.finish(ended)
            guard.require(ended)

    def _interrupted(self) -> None:
        if self._detach.placing:
            # voxd may already be dialing the call this request asked for.
            self._follower.finish(self._follower.hang_up(self._detach.call_id))
        else:
            self._unless_ended(self._detach.interrupted)

    def _signalled(self, error: DetachSignalError) -> None:
        """Leave after a supervisor's stop signal: the call is left to voxd."""
        self._unless_ended(lambda: self._detach.signalled(error))

    def _unless_ended(self, leave: Callable[[], typer.Exit]) -> None:
        """Leave with *leave*'s line, unless the call was already seen to end.

        A call that ended while this invocation waited for its handoff to seal
        gets its report, not a claim that it is live.
        """
        ended = self._detach.last_end
        if ended is None:
            raise leave()
        self._follower.finish(ended)
