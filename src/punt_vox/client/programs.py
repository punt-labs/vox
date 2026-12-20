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
)

if TYPE_CHECKING:
    from punt_vox.client.command import CommandChannel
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
        """Turn a Program on from the authored *request*; absent fields stay off."""
        fields: dict[str, object] = {}
        if request.style is not None:
            fields["style"] = request.style
        if request.vibe is not None:
            fields["vibe"] = request.vibe
        if request.name is not None:
            fields["name"] = request.name
        if request.prompts is not None:
            fields["base_prompt"] = request.prompts.base
            fields["variations"] = list(request.prompts.variations)
        return self._outcome(await self._channel.send("program_on", **fields))

    async def stop(self) -> CommandOutcome:
        """Halt the active Program."""
        return self._outcome(await self._channel.send("program_stop"))

    async def advance(self) -> CommandOutcome:
        """User transport next: step the replay cursor forward, or skip a Program."""
        return self._outcome(await self._channel.send("program_next"))

    async def prev(self) -> CommandOutcome:
        """User transport prev: step the replay cursor back one part."""
        return self._outcome(await self._channel.send("program_prev"))

    async def pause(self) -> CommandOutcome:
        """Suspend the active source in place (transport pause)."""
        return self._outcome(await self._channel.send("program_pause"))

    async def resume(self) -> CommandOutcome:
        """Continue a suspended source (transport resume)."""
        return self._outcome(await self._channel.send("program_resume"))

    async def select(self, request: SelectionRequest) -> CommandOutcome:
        """Replay a Selection resolved by album id (direct) or by tags."""
        fields: dict[str, object] = {}
        if request.id is not None:
            fields["album_id"] = request.id
        if request.style is not None:
            fields["style"] = request.style
        if request.vibe is not None:
            fields["vibe"] = request.vibe
        if request.name is not None:
            fields["name"] = request.name
        return self._outcome(await self._channel.send("program_select", **fields))

    async def catalog(self) -> tuple[ProgramSummary, ...]:
        """Return every album as a catalogue summary."""
        resp = await self._channel.send("program_list")
        with self._channel.guard():
            obj = JsonObject.coerce(resp, "program_list")
            return tuple(
                self._summary(JsonObject.coerce(item, "program_list.programs"))
                for item in obj.require_list("programs")
            )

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
            )

    @staticmethod
    def _started(obj: JsonObject) -> tuple[int, ...]:
        """Read the track indices a ``program_on`` creation started."""
        raw = obj.require_list("started")
        ints = tuple(i for i in raw if isinstance(i, int) and not isinstance(i, bool))
        if len(ints) != len(raw):
            msg = "command: field 'started' must be a list of integers"
            raise ValueError(msg)
        return ints

    @staticmethod
    def _summary(obj: JsonObject) -> ProgramSummary:
        """Parse one catalogue entry (id, tags, counts) from the wire."""
        return ProgramSummary(
            id=obj.require_str("id"),
            style=obj.require_str("style"),
            vibe=obj.require_str("vibe"),
            format=obj.require_str("format"),
            ready=obj.require_int("ready"),
            total=obj.opt_int("total") or 0,
            name=obj.opt_str("name"),
            failed=obj.opt_int("failed") or 0,
            last_failure=obj.opt_str("last_failure"),
            unrecorded=obj.opt_strings("unrecorded"),
            error=obj.opt_str("error"),
            making=obj.opt_bool("making") is True,
            unmade=obj.opt_int("unmade") or 0,
            last_unmade=obj.opt_str("last_unmade"),
        )
