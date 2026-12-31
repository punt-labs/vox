"""The daemon-facing seam every client surface calls -- ``ProgramGateway``.

The surfaces (the ``mic`` MCP tools and the ``vox music`` CLI) are thin adapters
over this one Protocol: they translate MCP/CLI semantics into gateway calls and
render what comes back, holding no daemon logic themselves. Production backs it
with :class:`~punt_vox.client.gateway.ClientProgramGateway` (WebSocket to
``voxd``); tests inject an in-memory fake. No method takes a session or an owner
-- ``voxd`` state is machine-universal, so any client drives any command and
every client can read the authoritative status (design section 4).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from punt_vox.core.types.programs.control import (
    CommandOutcome,
    ProgramSummary,
    SelectionRequest,
    StartRequest,
)
from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.playback_settings import SettingChange
from punt_vox.core.types.programs.program_view import ProgramView
from punt_vox.core.types.programs.status import ProgramStatus

__all__ = ["ProgramGateway"]


@runtime_checkable
class ProgramGateway(Protocol):
    """The set of Program operations a client surface issues against ``voxd``."""

    def status(self) -> ProgramStatus:
        """Return the daemon's authoritative Program status, read fresh per call.

        Never a client-side cache: a caller asking "what is playing?" gets what
        the daemon actually holds, so no stale shadow can drift.
        """
        ...

    def start(self, request: StartRequest) -> CommandOutcome:
        """Start making the tracks of the authored ``request`` (``music create``)."""
        ...

    def stop(self) -> CommandOutcome:
        """Turn the active Program off."""
        ...

    def advance(self) -> CommandOutcome:
        """User transport next: step the replay cursor forward, or skip a Program."""
        ...

    def prev(self) -> CommandOutcome:
        """User transport prev: step back one part, or start the first one again."""
        ...

    def pause(self) -> CommandOutcome:
        """Suspend the active source in place (transport pause)."""
        ...

    def resume(self) -> CommandOutcome:
        """Continue a suspended source (transport resume)."""
        ...

    def skip_back(self) -> CommandOutcome:
        """Move ten seconds back in the playing track."""
        ...

    def skip_forward(self) -> CommandOutcome:
        """Move ten seconds on in the playing track."""
        ...

    def playback_settings(self, kind: Format) -> SettingChange:
        """Return how programs of *kind* play, and a warning if that is not saved."""
        ...

    def set_shuffle(self, kind: Format, *, on: bool) -> SettingChange:
        """Turn shuffle on or off for programs of *kind*."""
        ...

    def set_repeat(self, kind: Format, *, on: bool) -> SettingChange:
        """Turn repeat on or off for programs of *kind*."""
        ...

    def set_speed(self, kind: Format, speed: float) -> SettingChange:
        """Play programs of *kind* at *speed* from now on."""
        ...

    def select(self, request: SelectionRequest) -> CommandOutcome:
        """Replay a Selection resolved by id (direct) or by tags (the ``play`` path)."""
        ...

    def catalog(self) -> tuple[ProgramSummary, ...]:
        """Return every album, grouped for a ``list`` surface."""
        ...

    def show(self, program: str) -> ProgramView:
        """Return the parts of the program with that id or name, and its faults."""
        ...
