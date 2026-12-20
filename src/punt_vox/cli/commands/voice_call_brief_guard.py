"""Fail a call placed with a brief that voxd never took."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

import typer

if TYPE_CHECKING:
    from punt_vox.cli.commands.voice_call_status import CallStatusView

__all__ = ["BriefGuard"]

_NOT_BRIEFED: Final = "voxd did not accept the brief; restart voxd"


@final
class BriefGuard:
    """Check that a call placed with a brief came back carrying its handoff.

    An old voxd ignores the ``brief`` field and places a call that cannot take
    notes. Its status then has no handoff, and the session must be told to
    restart voxd rather than wait for answers that cannot come.
    """

    __slots__ = ("_is_briefed",)
    _is_briefed: bool

    def __new__(cls, fields: dict[str, object]) -> Self:
        """Guard the call that the start *fields* ask for."""
        self = super().__new__(cls)
        self._is_briefed = "brief" in fields
        return self

    def is_unbriefed(self, status: CallStatusView) -> bool:
        """Return whether *status* is of a briefed call that has no handoff."""
        return self._is_briefed and status.handoff is None

    @staticmethod
    def announce() -> None:
        """Tell the session that the brief never reached the call."""
        typer.echo(_NOT_BRIEFED, err=True)

    def require(self, status: CallStatusView) -> None:
        """Print why and exit 1 when *status* is of a call the brief never reached.

        Raises:
            typer.Exit: Exit 1 when the brief was sent and *status* has no handoff.
        """
        if self.is_unbriefed(status):
            self.announce()
            raise typer.Exit(1)
