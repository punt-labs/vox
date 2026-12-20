"""The ``worker_cleanup`` RPC: what the daemon's startup cleanup left undone."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.core.types.worker_cleanup import CleanupReport
from punt_vox.daemon.wire_reply import WireReply

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

    from punt_vox.daemon.types import MessageHandler


@final
class CleanupHandlers:
    """Hold the startup cleanup report and answer clients that ask for it.

    It outlives a failed worker recovery, so a client can learn that the
    cleanup did not run.
    """

    __slots__ = ("_report",)
    _report: CleanupReport
    ROUTES: ClassVar[tuple[str, ...]] = ("worker_cleanup",)

    def __new__(cls) -> Self:
        """Start with a report that says cleanup has not run."""
        self = super().__new__(cls)
        self._report = CleanupReport.pending()
        return self

    def record(self, report: CleanupReport) -> None:
        """Replace the report with the outcome of this daemon's startup."""
        self._report = report

    def recovery_failed(self) -> None:
        """Report that no cleanup ran because worker recovery itself failed."""
        self._report = CleanupReport(("worker startup recovery failed",))

    def handlers(self) -> dict[str, MessageHandler]:
        """Expose the cleanup RPC."""
        return dict.fromkeys(self.ROUTES, self.handle)

    async def handle(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Reply with the report."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        await reply.send({"type": "worker_result", "result": self._report.to_wire()})
