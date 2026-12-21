"""Ask voxd once where a call stands after the view of it was cut off."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdProtocolError,
    VoxdRefusedError,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from punt_vox.cli.commands.voice_call_control import CallControl
    from punt_vox.cli.commands.voice_call_departure import Departure
    from punt_vox.cli.commands.voice_call_detach import CallDetach
    from punt_vox.cli.commands.voice_call_status import CallStatusView

__all__ = ["CallProbe"]


@final
class CallProbe:
    """One status read, and what each answer lets ``vox call`` claim."""

    __slots__ = ("_control", "_detach")
    _control: CallControl
    _detach: CallDetach

    def __new__(cls, control: CallControl, detach: CallDetach) -> Self:
        """Probe through the ``call_*`` RPC client *control* for *detach*'s call."""
        self = super().__new__(cls)
        self._control = control
        self._detach = detach
        return self

    async def where(self, departure: Departure) -> CallStatusView:
        """Return the call's final status when it already ended.

        Anything else is said in one line and raised as the exit: still live,
        possibly live (voxd answered unreadably, or the connection dropped),
        no longer reported, another call running instead, or voxd refusing
        connections, in which case what became of the call cannot be told.

        Raises:
            typer.Exit: Exit *departure*'s code unless the call has ended.
        """
        detach = self._detach
        status = await self._answered(self._control.request("status"), departure)
        if status.call_id != detach.call_id:
            raise detach.absent(departure, other_running=status.running)
        # Kept before anything can interrupt: a signal handled before this
        # result is delivered must see the end this read found.
        detach.saw(status)
        if status.running:
            raise detach.leave(departure)
        return status

    async def _answered(
        self, read: Awaitable[CallStatusView], departure: Departure
    ) -> CallStatusView:
        """Await the status read; a failed one is said, not guessed at."""
        detach = self._detach
        try:
            return await read
        except VoxdRefusedError:
            # A refusal proves nothing listens, not that the call is gone: voxd
            # stopping closes its port while the call winds down. A rejected
            # handshake or a dropped socket leaves the call possibly running.
            raise detach.unreachable(departure) from None
        except VoxdConnectionError:
            raise detach.unavailable(departure) from None
        except VoxdProtocolError:
            raise detach.unsure(departure) from None
