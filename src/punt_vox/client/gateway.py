"""The production :class:`ProgramGateway` -- a WebSocket adapter over ``voxd``.

``ClientProgramGateway`` is the seam between the client surfaces and the wire:
it runs each gateway verb as the matching :class:`ProgramClient` coroutine on a
fresh connection. ``ProgramClient`` parses the daemon's replies into the domain
value objects the surfaces render (:class:`ProgramStatus`,
:class:`CommandOutcome`, :class:`ProgramSummary`), so this gateway holds no
policy of its own -- authoring, rendering, and error presentation stay in the
surfaces; the daemon owns the state.

Every verb raises what the client raises: ``VoxdConnectionError`` when the daemon
is unreachable, ``VoxdRejectionError`` when it refuses the request, and
``VoxdProtocolError`` when the reply fails validation or the deadline expires.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.client.driver import SyncDriver
from punt_vox.client.programs import ProgramClient

if TYPE_CHECKING:
    from punt_vox.client.vox_client import VoxClient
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

__all__ = ["ClientProgramGateway"]


@final
class ClientProgramGateway:
    """Back the ``ProgramGateway`` seam with WebSocket calls to ``voxd``."""

    __slots__ = ("_driver",)
    _driver: SyncDriver

    def __new__(cls, driver: SyncDriver) -> Self:
        """Create a program gateway that reaches the daemon through *driver*."""
        self = super().__new__(cls)
        self._driver = driver
        return self

    @classmethod
    def to_daemon(cls) -> Self:
        """Create a gateway to the daemon the ``VOXD_*`` environment names."""
        return cls(SyncDriver())

    def status(self) -> ProgramStatus:
        """Return the daemon's authoritative Program status, read fresh."""
        return self._driver.drive(lambda c: self._programs(c).status())

    def start(self, request: StartRequest) -> CommandOutcome:
        """Start making the tracks of the authored ``request``."""
        return self._driver.drive(lambda c: self._programs(c).start(request))

    def stop(self) -> CommandOutcome:
        """Halt the active Program."""
        return self._driver.drive(lambda c: self._programs(c).stop())

    def advance(self) -> CommandOutcome:
        """User transport next: step the replay cursor forward, or skip a Program."""
        return self._driver.drive(lambda c: self._programs(c).advance())

    def prev(self) -> CommandOutcome:
        """User transport prev: step back one part, or start the first one again."""
        return self._driver.drive(lambda c: self._programs(c).prev())

    def pause(self) -> CommandOutcome:
        """Suspend the active source in place (transport pause)."""
        return self._driver.drive(lambda c: self._programs(c).pause())

    def resume(self) -> CommandOutcome:
        """Continue a suspended source (transport resume)."""
        return self._driver.drive(lambda c: self._programs(c).resume())

    def skip_back(self) -> CommandOutcome:
        """Move ten seconds back in the playing track."""
        return self._driver.drive(lambda c: self._programs(c).skip_back())

    def skip_forward(self) -> CommandOutcome:
        """Move ten seconds on in the playing track."""
        return self._driver.drive(lambda c: self._programs(c).skip_forward())

    def playback_settings(self, kind: Format) -> SettingChange:
        """Return how programs of *kind* play, and a warning if that is not saved."""
        return self._driver.drive(lambda c: self._programs(c).playback_settings(kind))

    def set_shuffle(self, kind: Format, *, on: bool) -> SettingChange:
        """Turn shuffle on or off for programs of *kind*."""
        return self._driver.drive(lambda c: self._programs(c).set_shuffle(kind, on=on))

    def set_repeat(self, kind: Format, *, on: bool) -> SettingChange:
        """Turn repeat on or off for programs of *kind*."""
        return self._driver.drive(lambda c: self._programs(c).set_repeat(kind, on=on))

    def set_speed(self, kind: Format, speed: float) -> SettingChange:
        """Play programs of *kind* at *speed* from now on."""
        return self._driver.drive(lambda c: self._programs(c).set_speed(kind, speed))

    def select(self, request: SelectionRequest) -> CommandOutcome:
        """Replay a Selection resolved by id (direct) or by tags."""
        return self._driver.drive(lambda c: self._programs(c).select(request))

    def catalog(self) -> tuple[ProgramSummary, ...]:
        """Return every album, parsed from the ``program_list`` reply."""
        return self._driver.drive(lambda c: self._programs(c).catalog())

    def show(self, program: str) -> ProgramView:
        """Return the parts of the program with that id or name, and its faults."""
        return self._driver.drive(lambda c: self._programs(c).show(program))

    @staticmethod
    def _programs(client: VoxClient) -> ProgramClient:
        """Return the Program commands over *client*'s open connection."""
        return ProgramClient(client.commands)
