"""The ``vibe`` MCP tool's wiring: the real trace file and config files.

``VibeCommand`` opens no file; this composition root hands it ``ConfigWriter``
and the ``MusicPreference`` that owns the shared ``VibeTraceLog``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.config_writer import ConfigWriter
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.mcp.vibe_command import MusicPreference, VibeCommand

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.mcp.vibe_command import VibeSession

__all__ = ["VibeTool"]


@final
class VibeTool:
    """Apply one vibe change through the config files the session writes to."""

    __slots__ = ("_command",)
    _command: VibeCommand

    def __new__(
        cls,
        session: VibeSession,
        gateway: ProgramGateway,
        config_dir_finder: Callable[[], Path],
        pref: MusicPreference,
    ) -> Self:
        """Wire a vibe command; the config directory is resolved at write time."""
        self = super().__new__(cls)
        config = ConfigWriter(config_dir_finder)
        self._command = VibeCommand(session, gateway, config, pref)
        return self

    @staticmethod
    def preference() -> MusicPreference:
        """Return the session's music register over the user's vibe-trace file."""
        return MusicPreference(VibeTraceLog.default())

    def apply(self, mood: str | None, tags: str | None, mode: str | None) -> str:
        """Return the JSON reply for the vibe change."""
        return self._command.apply(mood, tags, mode)
