"""What the vibe command needs from the outside: a trace file and the config files.

The MCP server passes ``VibeTraceLog`` and ``ConfigWriter``; tests pass
in-memory doubles. The command never opens a file itself.
"""

from __future__ import annotations

from typing import Protocol

__all__ = ["RefreshableSession", "TraceLog", "VibeConfig", "VibeWrite"]


class TraceLog(Protocol):
    """The durable vibe-trace sink: one human-greppable line per event."""

    def record(self, event: str) -> None:
        """Append *event* as one line; a write fault is the sink's to report."""
        ...


class RefreshableSession(Protocol):
    """A session that re-reads its state from the config files."""

    def refresh_from_config(self, *, strict: bool = False) -> str | None:
        """Re-read the config files; a strict read raises for an unreadable one."""
        ...


class VibeWrite(Protocol):
    """How one config write ended."""

    @property
    def error(self) -> str | None:
        """Return why the write failed; ``None`` when it landed is the contract."""
        ...

    def reply(self, payload: dict[str, object]) -> str:
        """Return the JSON reply: *payload*, or the error envelope on a failure."""
        ...


class VibeConfig(Protocol):
    """The config files the vibe command refreshes from and writes to."""

    def refresh(self, session: RefreshableSession) -> str | None:
        """Refresh *session*; return an error envelope, ``None`` when it read."""
        ...

    def write_fields(self, updates: dict[str, str]) -> VibeWrite:
        """Persist *updates*; report a fault in the result instead of raising."""
        ...
