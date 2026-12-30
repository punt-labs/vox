"""Drive one initialized ElevenLabs conversation and pair tool results."""

from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.voice_agent._decode import EventDecoder, Message
from punt_vox.daemon.voice_agent._socket import Socket
from punt_vox.daemon.voice_agent.events import (
    AgentToolResponse,
    ClientToolCall,
    Metadata,
    Ping,
)
from punt_vox.daemon.voice_agent.fault import ConvAIError
from punt_vox.daemon.voice_agent.writer import ConversationWriter

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from websockets.asyncio.client import ClientConnection

    from punt_vox.daemon.voice_agent.contracts import (
        OptionalTrace,
        SessionOptions,
    )
    from punt_vox.daemon.voice_agent.events import Decoded, Event

__all__ = ["Conversation"]

_METADATA_TIMEOUT_S = 15


@final
class ToolCalls:
    """Remember tool IDs independently of their outgoing wire messages."""

    __slots__ = ("_calls",)
    _calls: dict[str, bool]

    def __new__(cls) -> Self:
        """Create an empty conversation's tool-call ledger."""
        self = super().__new__(cls)
        self._calls = {}
        return self

    def admit(self, call: ClientToolCall) -> bool:
        """Remember new calls and reject duplicates, even after a reply."""
        if call.tool_call_id in self._calls:
            return False
        self._calls[call.tool_call_id] = call.expects_response
        return True

    def claim(self, tool_call_id: str) -> None:
        """Consume the one response allowed for a pending client tool call."""
        if not self._calls.get(tool_call_id):
            msg = "No pending ElevenLabs client tool call expects that result"
            raise ValueError(msg)
        self._calls[tool_call_id] = False


@final
class ConversationSender:
    """Frame and trace outgoing messages on one conversation socket."""

    __slots__ = ("_writer",)
    _writer: ConversationWriter

    def __new__(cls, socket: ClientConnection, trace: OptionalTrace) -> Self:
        """Bind a socket and its optional trace."""
        self = super().__new__(cls)
        self._writer = ConversationWriter(socket, trace)
        return self

    async def send_text(self, text: str) -> None:
        """Send one user message to the active conversation."""
        await self._writer.send({"type": "user_message", "text": text}, "user_message")

    async def send_context(self, text: str) -> None:
        """Add hidden context without requesting an agent turn."""
        await self._writer.send(
            {"type": "contextual_update", "text": text},
            "contextual_update",
        )

    async def send_audio(self, pcm: bytes) -> None:
        """Send one chunk in the negotiated input audio format."""
        await self._writer.send(
            {"user_audio_chunk": base64.b64encode(pcm).decode("ascii")},
            "user_audio_chunk",
        )

    async def send_tool_result(
        self, tool_call_id: str, result: str, *, is_error: bool = False
    ) -> None:
        """Frame a tool result after its response has been claimed."""
        await self._writer.send(
            {
                "type": "client_tool_result",
                "tool_call_id": tool_call_id,
                "result": result,
                "is_error": is_error,
            },
            "client_tool_result",
            {"tool_call_id": tool_call_id, "is_error": is_error},
        )


@final
class Conversation:
    """Operate one session on one event loop, with one active event reader.

    Keep receiving while running a slow tool so protocol pings can be answered.
    The caller owns tool dispatch and reports its result against the given ID.
    """

    __slots__ = ("_metadata", "_sender", "_socket", "_tool_calls", "_trace")
    _tool_calls: ToolCalls
    _socket: ClientConnection
    _metadata: Metadata
    _trace: OptionalTrace
    _sender: ConversationSender

    def __new__(
        cls, socket: ClientConnection, metadata: Metadata, trace: OptionalTrace
    ) -> Self:
        """Wrap an initialized WebSocket connection."""
        self = super().__new__(cls)
        self._socket = socket
        self._metadata = metadata
        self._trace = trace
        self._sender = ConversationSender(socket, trace)
        self._tool_calls = ToolCalls()
        return self

    @classmethod
    @asynccontextmanager
    async def open(
        cls,
        signed_url: str,
        options: SessionOptions,
        *,
        trace: OptionalTrace = None,
        allow_loopback: bool = False,
    ) -> AsyncGenerator[Self]:
        """Send the session override and wait for metadata before yielding."""
        socket = await Socket.open(signed_url, allow_loopback=allow_loopback)
        try:
            if trace is not None:
                trace.record("note", "ws_open", {"signed_url": signed_url})
            metadata = await cls._initialize(socket, options, trace)
            yield cls(socket, metadata, trace)
        finally:
            await socket.close()

    @property
    def metadata(self) -> Metadata:
        """Return the negotiated conversation identity and audio formats."""
        return self._metadata

    async def receive(self) -> Event:
        """Deliver the next event, handling pings and replayed calls in place."""
        while True:
            event = await self._read(self._socket, self._trace)
            match event:
                case Metadata():
                    msg = "ElevenLabs sent duplicate conversation metadata"
                    raise ConvAIError(msg)
                case ClientToolCall() if not self._tool_calls.admit(event):
                    continue
                case ClientToolCall():
                    return event
                case _:
                    return event

    async def send_text(self, text: str) -> None:
        """Send one user message to the active conversation."""
        await self._sender.send_text(text)

    async def send_context(self, text: str) -> None:
        """Send hidden background information without requesting a turn."""
        await self._sender.send_context(text)

    async def send_audio(self, pcm: bytes) -> None:
        """Send one chunk in the negotiated input audio format."""
        await self._sender.send_audio(pcm)

    async def send_tool_result(
        self, tool_call_id: str, result: str, *, is_error: bool = False
    ) -> None:
        """Answer one pending client tool call at most once."""
        self._tool_calls.claim(tool_call_id)
        await self._sender.send_tool_result(tool_call_id, result, is_error=is_error)

    @staticmethod
    async def _start(
        socket: ClientConnection, options: SessionOptions, trace: OptionalTrace
    ) -> None:
        payload = options.start_message()
        await Socket.send(socket, payload)
        if trace is not None:
            trace.record(
                "send",
                payload["type"],
                options.trace_detail(),
            )

    @classmethod
    async def _initialize(
        cls, socket: ClientConnection, options: SessionOptions, trace: OptionalTrace
    ) -> Metadata:
        try:
            await cls._start(socket, options, trace)
            async with asyncio.timeout(_METADATA_TIMEOUT_S):
                return await cls._read_metadata(socket, trace)
        except TimeoutError:
            msg = "Timed out waiting for ElevenLabs conversation metadata"
            raise ConvAIError(msg) from None
        except EOFError:
            msg = "ElevenLabs closed the conversation before initialization"
            raise ConvAIError(msg) from None

    @classmethod
    async def _read_metadata(
        cls, socket: ClientConnection, trace: OptionalTrace
    ) -> Metadata:
        event = await cls._read(socket, trace)
        if not isinstance(event, Metadata):
            msg = "ElevenLabs sent conversation data before initialization metadata"
            raise ConvAIError(msg)
        return event

    @classmethod
    async def _read(
        cls, socket: ClientConnection, trace: OptionalTrace
    ) -> Event | Metadata:
        while True:
            message = Message.from_frame(await Socket.receive(socket))
            kind = message.text("type")
            event = EventDecoder(message).decode(kind)
            if event is None:
                if trace is not None:
                    trace.record("recv", "ignored_event", {})
                continue
            if trace is not None:
                trace.record("recv", kind, cls._trace_fields(event))
            if not isinstance(event, Ping):
                return event
            await Socket.send(socket, {"type": "pong", "event_id": event.event_id})
            if trace is not None:
                trace.record("send", "pong", {"event_id": event.event_id})

    @staticmethod
    def _trace_fields(
        event: Decoded,
    ) -> dict[str, object]:  # Each event has different fields.
        match event:
            case ClientToolCall():
                return {
                    "tool_call_id": event.tool_call_id,
                    "tool_name": event.tool_name,
                    **(
                        {
                            field: event.parameters.get(field)
                            for field in ("choice", "prompt_seq")
                        }
                        if event.tool_name == "steer_worker"
                        else {}
                    ),
                }
            case AgentToolResponse():
                return {
                    "tool_call_id": event.tool_call_id,
                    "is_error": event.is_error,
                    "tool_name": event.tool_name,
                    "tool_type": event.tool_type,
                    "is_called": event.is_called,
                }
            case Metadata():
                return {"conversation_id": event.conversation_id}
            case _:
                return {"event_id": event.event_id}
