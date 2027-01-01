"""The music Program controls on the ``voxd`` wire.

:class:`ProgramClient` turns each Program verb into its session-free
``program_*`` command and parses the reply into the domain values the surfaces
render (:class:`ProgramStatus`, :class:`CommandOutcome`, :class:`ProgramSummary`).
It runs over a connected client's :class:`CommandChannel`.

Every verb raises what the channel raises: ``VoxdConnectionError`` when the
daemon is unreachable, ``VoxdRejectionError`` when it refuses the request, and
``VoxdProtocolError`` when the reply fails validation or the deadline expires.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self, final

from punt_vox.core.types.programs import (
    CommandOutcome,
    JsonObject,
    ProgramStatus,
    ProgramSummary,
    SettingChange,
)
from punt_vox.core.types.programs.playback_settings import SettingsRequest
from punt_vox.core.types.programs.program_view import ProgramView
from punt_vox.core.types.programs.track_origin import NO_SOURCE, BasedOn

if TYPE_CHECKING:
    from punt_vox.client.command import CommandChannel
    from punt_vox.core.types.programs import Format
    from punt_vox.core.types.programs.control import SelectionRequest, StartRequest

__all__ = ["ProgramClient"]


@final
class ProgramClient:
    """Send the Program commands over one connection and parse the replies."""

    __slots__ = ("_channel",)

    _channel: CommandChannel

    def __new__(cls, channel: CommandChannel) -> Self:
        """Create a Program client that sends over *channel*."""
        self = super().__new__(cls)
        self._channel = channel
        return self

    async def status(self) -> ProgramStatus:
        """Return the daemon's authoritative Program status."""
        resp = await self._channel.send("program_status")
        with self._channel.guard():
            obj = JsonObject.coerce(resp, "program_status")
            return ProgramStatus.from_wire(obj.require_object("status"))

    async def start(self, request: StartRequest) -> CommandOutcome:
        """Start making the tracks of the authored *request*."""
        return self._outcome(
            await self._channel.send("program_create", **request.wire_fields())
        )

    async def stop(self) -> CommandOutcome:
        """Halt the active Program."""
        return self._outcome(await self._channel.send("program_stop"))

    async def advance(self) -> CommandOutcome:
        """User transport next: step the replay cursor forward, or skip a Program."""
        return self._outcome(await self._channel.send("program_next"))

    async def prev(self) -> CommandOutcome:
        """User transport prev: step back one part, or start the first one again."""
        return self._outcome(await self._channel.send("program_prev"))

    async def pause(self) -> CommandOutcome:
        """Suspend the active source in place (transport pause)."""
        return self._outcome(await self._channel.send("program_pause"))

    async def resume(self) -> CommandOutcome:
        """Continue a suspended source (transport resume)."""
        return self._outcome(await self._channel.send("program_resume"))

    async def skip_back(self) -> CommandOutcome:
        """Move ten seconds back in the playing track."""
        return self._outcome(await self._channel.send("program_back"))

    async def skip_forward(self) -> CommandOutcome:
        """Move ten seconds on in the playing track."""
        return self._outcome(await self._channel.send("program_forward"))

    async def playback_settings(self, kind: Format) -> SettingChange:
        """Return how programs of *kind* play, and a warning if that is not saved."""
        return await self._settings(SettingsRequest(kind))

    async def set_shuffle(self, kind: Format, *, on: bool) -> SettingChange:
        """Turn shuffle on or off for programs of *kind*."""
        return await self._settings(SettingsRequest(kind, shuffle=on))

    async def set_repeat(self, kind: Format, *, on: bool) -> SettingChange:
        """Turn repeat on or off for programs of *kind*."""
        return await self._settings(SettingsRequest(kind, repeat=on))

    async def set_speed(self, kind: Format, speed: float) -> SettingChange:
        """Play programs of *kind* at *speed* from now on."""
        return await self._settings(SettingsRequest(kind, speed=speed))

    async def _settings(self, request: SettingsRequest) -> SettingChange:
        """Send *request* and read the settings and the warning of the reply."""
        resp = await self._channel.send("program_settings", **request.wire_fields())
        with self._channel.guard():
            return SettingChange.from_wire(JsonObject.coerce(resp, "program_settings"))

    async def select(self, request: SelectionRequest) -> CommandOutcome:
        """Play the program that *request* names, or the last one again."""
        return self._outcome(
            await self._channel.send("program_play", **request.wire_fields())
        )

    async def catalog(self) -> tuple[ProgramSummary, ...]:
        """Return every album as a catalogue summary."""
        resp = await self._channel.send("program_list")
        with self._channel.guard():
            obj = JsonObject.coerce(resp, "program_list")
            return tuple(
                ProgramSummary.from_wire(
                    JsonObject.coerce(item, "program_list.programs")
                )
                for item in obj.require_list("programs")
            )

    async def show(self, program: str) -> ProgramView:
        """Return the parts of the program with that id or name, and its faults."""
        resp = await self._channel.send("program_show", program=program)
        with self._channel.guard():
            return ProgramView.from_wire(JsonObject.coerce(resp, "program_show"))

    # Any: the reply is the daemon's JSON object, narrowed here.
    def _outcome(self, resp: dict[str, Any]) -> CommandOutcome:
        """Read the applied/rejected result from a command reply.

        An absent ``applied`` flag means the command was accepted at enqueue.
        An explicit false flag means rejection; a missing or empty message
        receives a non-empty fallback so the refusal remains visible.
        """
        with self._channel.guard():
            obj = JsonObject.coerce(resp, "command")
            applied = obj.opt_bool("applied") is not False
            message = obj.opt_str("message") or ("" if applied else "command rejected")
            started = self._started(obj) if "started" in resp else None
            return CommandOutcome(
                applied=applied,
                message=message,
                started=started,
                album=obj.opt_str("album"),
                album_id=obj.opt_str("album_id"),
                style=obj.opt_str("style"),
                user_request=obj.opt_str("user_request") or "",
                based_on=obj.opt_built("based_on", BasedOn.from_wire) or NO_SOURCE,
            )

    @staticmethod
    def _started(obj: JsonObject) -> tuple[int, ...]:
        """Read the track indices a ``program_create`` creation started."""
        raw = obj.require_list("started")
        ints = tuple(i for i in raw if isinstance(i, int) and not isinstance(i, bool))
        if len(ints) != len(raw):
            msg = "command: field 'started' must be a list of integers"
            raise ValueError(msg)
        return ints
