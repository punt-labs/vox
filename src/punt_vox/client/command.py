"""Session-free commands to ``voxd`` and the guard that reads their replies.

Most daemon RPCs are one request and one reply. :class:`CommandChannel` stamps
the wire type and a fresh request id, so a new command needs no bespoke message
assembly, and its :meth:`CommandChannel.guard` turns a malformed reply into the
client's own ``VoxdProtocolError``. No ``owner_id`` travels with a command:
``voxd`` state is machine-universal.
"""

from __future__ import annotations

import contextlib
import uuid
from typing import TYPE_CHECKING, Any, Self, final

from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.core.types.programs import JsonObject
from punt_vox.core.types.session_settings import SettingsReply
from punt_vox.core.types.session_view import SessionView
from punt_vox.core.types.vibe_nudge import NudgeReply
from punt_vox.core.types.voice_selection import VoiceSelection

if TYPE_CHECKING:
    from collections.abc import Generator

    from punt_vox.client.transport import VoxdTransport
    from punt_vox.core.types.session_settings import SettingsRequest
    from punt_vox.core.types.session_view import ViewRequest
    from punt_vox.core.types.vibe_nudge import NudgeRequest

__all__ = ["CommandChannel"]

# Every command is a short request/response exchange.
_TIMEOUT_COMMAND = 5.0
# The user waits on a hook, so what a hook asks gives up sooner.
_TIMEOUT_HOOK = 2.0


@final
class CommandChannel:
    """Send one session-free command over a transport and read its reply."""

    __slots__ = ("_transport",)

    _transport: VoxdTransport

    def __new__(cls, transport: VoxdTransport) -> Self:
        """Create a channel that sends over *transport*."""
        self = super().__new__(cls)
        self._transport = transport
        return self

    # Any: the reply is the daemon's JSON object, narrowed by the caller.
    async def send(self, msg_type: str, **fields: object) -> dict[str, Any]:
        """Send a *msg_type* command carrying *fields*; return its one reply.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object or the response
                deadline expires.
        """
        msg: dict[str, object] = {
            "type": msg_type,
            "id": uuid.uuid4().hex[:12],
            **fields,
        }
        return await self._transport.send_and_recv(msg, timeout=_TIMEOUT_COMMAND)

    @staticmethod
    def read_selection(reply: dict[str, Any]) -> VoiceSelection:
        """Return the whole voice choice a ``select_voice`` *reply* carries.

        Raises:
            VoxdProtocolError: If the reply's fields fail validation.
        """
        with CommandChannel.guard():
            return VoiceSelection.from_wire(JsonObject.coerce(reply, "select_voice"))

    async def settings(self, request: SettingsRequest) -> SettingsReply:
        """Change a repo's notify level, speak mode or vibe; return what was written.

        The daemon is the only writer of these settings. A change the files
        refuse is a reply carrying the ``error`` and nothing written.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, its fields fail
                validation, or the response deadline expires.
        """
        msg = {"type": "session_settings", "id": uuid.uuid4().hex[:12]}
        reply = await self._transport.send_and_recv(
            {**msg, **request.fields()}, timeout=_TIMEOUT_COMMAND
        )
        with CommandChannel.guard():
            return SettingsReply.from_wire(JsonObject.coerce(reply, "session_settings"))

    async def view(self, request: ViewRequest) -> SessionView:
        """Return the notify level, speak mode and vibe in force for *request*.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, its fields fail
                validation, or the response deadline expires.
        """
        msg = {"type": "session_view", "id": uuid.uuid4().hex[:12]}
        reply = await self._transport.send_and_recv(
            {**msg, **request.fields()}, timeout=_TIMEOUT_HOOK
        )
        with CommandChannel.guard():
            return SessionView.from_wire(JsonObject.coerce(reply, "session_view"))

    async def nudge(self, request: NudgeRequest) -> NudgeReply:
        """Count one prompt toward the vibe reminder; return where the count stands.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, its fields fail
                validation, or the response deadline expires.
        """
        msg = {"type": "vibe_nudge", "id": uuid.uuid4().hex[:12]}
        reply = await self._transport.send_and_recv(
            {**msg, **request.fields()}, timeout=_TIMEOUT_HOOK
        )
        with CommandChannel.guard():
            return NudgeReply.from_wire(JsonObject.coerce(reply, "vibe_nudge"))

    @staticmethod
    @contextlib.contextmanager
    def guard() -> Generator[None]:
        """Surface a wire-parse failure as a ``VoxdProtocolError``.

        ``JsonObject`` raises ``ValueError`` on a malformed or missing field,
        carrying its own field-path context. At the public client boundary that
        must become the client's own ``VoxdProtocolError``, so a caller catches
        every failure as a :class:`~punt_vox.VoxError` rather than a bare
        ``ValueError`` leaking the daemon's wire shape.
        """
        try:
            yield
        except ValueError as exc:
            raise VoxdProtocolError(f"malformed reply from voxd: {exc}") from exc
