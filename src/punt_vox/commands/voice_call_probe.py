"""Ask voxd once where a call stands after the view of it was cut off."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.client_errors import VoxdConnectionError, VoxdProtocolError

if TYPE_CHECKING:
    from punt_vox.commands.voice_call_control import CallControl
    from punt_vox.commands.voice_call_detach import CallDetach
    from punt_vox.commands.voice_call_status import CallStatusView

__all__ = ["CallProbe"]


@final
class CallProbe:
    """One status read, and what each answer lets ``vox call`` claim."""

    __slots__ = ("_control",)
    _control: CallControl

    def __new__(cls, control: CallControl) -> Self:
        """Probe through the ``call_*`` RPC client *control*."""
        self = super().__new__(cls)
        self._control = control
        return self

    async def where(self, detach: CallDetach, cause: str, code: int) -> CallStatusView:
        """Return the call's final status when it already ended.

        Anything else is said in one line and raised as the exit: still live,
        possibly live (voxd answered unreadably), no longer reported, or voxd
        unreachable, in which case no call is running.

        Raises:
            typer.Exit: Exit *code* unless the call has ended.
        """
        try:
            status = await self._control.request("status")
        except VoxdConnectionError:
            raise detach.unreachable(cause, code) from None
        except VoxdProtocolError:
            raise detach.unsure(cause, code) from None
        if status.call_id != detach.call_id:
            raise detach.gone(cause, code)
        if status.running:
            raise detach.leave(cause, code)
        return status
