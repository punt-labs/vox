"""What the vibe command needs from the outside: a trace file and the daemon.

The MCP server passes ``VibeTraceLog`` and ``SettingsExchange``; tests pass
in-memory doubles. The command never opens a file or a socket itself.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from punt_vox.core.types.session_settings import SettingsReply
    from punt_vox.core.vibe import VibeChange

__all__ = ["TraceLog", "VibeSender"]


class TraceLog(Protocol):
    """The durable vibe-trace sink: one human-greppable line per event."""

    def record(self, event: str) -> None:
        """Append *event* as one line; a write fault is the sink's to report."""
        ...


class VibeSender(Protocol):
    """The way to the daemon, the only writer of the vibe."""

    def send_vibe(
        self,
        change: VibeChange,
        session: str | None = None,  # None: an app with no sessions.
    ) -> SettingsReply:
        """Ask the daemon to apply *change* for *session*, or the repo's default.

        A failure is in the reply.
        """
        ...
