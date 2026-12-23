"""Speech request parsing and replies shared by synthesis and recording."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Self

from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_tuning import VoiceTuning
from punt_vox.daemon._parse import WireMessage
from punt_vox.daemon.dedup.once_window import OnceWindow
from punt_vox.daemon.providers.api_key import ApiKeyCheck
from punt_vox.daemon.speech_preparation import (
    SYNTHESIS_REJECTIONS,
    EmptyNormalizedTextError,
    SpeechPreparation,
)
from punt_vox.daemon.speech_reply import SpeechReply
from punt_vox.daemon.wire_fault import SafeFault

if TYPE_CHECKING:
    from collections.abc import Callable

    from starlette.websockets import WebSocket

    from punt_vox.daemon.dedup import DedupHit
    from punt_vox.daemon.synthesis import SynthesisPipeline
    from punt_vox.daemon.synthesis_result import SynthesisOutcome
    from punt_vox.daemon.voice_selection.speech_defaults import SpeechDefaults

__all__ = ["SpeechRequest"]

logger = logging.getLogger(__name__)

# A per-request key is checked where it enters the daemon, before any provider
# puts it in a header; the message names the wire field, never the key.
_REQUEST_KEY = ApiKeyCheck("the request's api_key")


@dataclass(frozen=True, slots=True)
class SpeechRequest:
    """Bundle parsed synthesis fields and their ID-stamped reply channel."""

    text: str
    spec: SynthesisSpec
    request_id: str
    websocket: WebSocket
    once: int = 0  # Seconds in which an identical sentence is a duplicate; 0: off.

    @property
    def _wire(self) -> SpeechReply:
        return SpeechReply(self.websocket, self.request_id)

    @classmethod
    def from_msg(cls, msg: dict[str, object], websocket: WebSocket) -> Self:
        """Parse a wire message into a request, validating at the boundary.

        A string-typed field raises ``ValueError`` on a non-string value while a
        numeric field accepts a JSON number (via the parse helpers); empty,
        whitespace-only or non-UTF-8 text, an ``api_key`` no HTTP header may
        carry, and any rate or voice settings :meth:`SynthesisSpec.validate`
        refuses are rejected here, so both handlers share one validation point.

        Raises:
            ValueError: If the message has no speech text or an invalid field.
        """
        text = WireMessage(msg).required_str("text")
        if not text.strip():
            raise ValueError("empty text")
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("text must be valid UTF-8") from None
        # An unset provider, model or voice is filled from the daemon's held choice
        # by :meth:`resolved`; only a field the client names is its own.
        spec = SynthesisSpec(
            voice=WireMessage(msg).optional_str("voice"),
            provider=WireMessage(msg).optional_str("provider"),
            repo=WireMessage(msg).optional_str("repo"),
            model=WireMessage(msg).optional_str("model"),
            rate=WireMessage(msg).optional_int("rate"),
            language=WireMessage(msg).optional_str("language"),
            vibe_tags=WireMessage(msg).optional_str("vibe_tags"),
            tuning=cls._tuning(msg),
            api_key=_REQUEST_KEY.require(WireMessage(msg).optional_str("api_key")),
        )
        spec.validate()
        request_id = str(msg.get("id", ""))
        once = WireMessage(msg).optional_int("once") or 0
        return cls(
            text=text,
            spec=spec,
            request_id=request_id,
            websocket=websocket,
            once=once,
        )

    @staticmethod
    def _tuning(msg: dict[str, object]) -> VoiceTuning:
        """Return the voice settings a wire message carries."""
        boost = msg.get("speaker_boost")
        return VoiceTuning(
            stability=WireMessage(msg).optional_float("stability"),
            similarity=WireMessage(msg).optional_float("similarity"),
            style=WireMessage(msg).optional_float("style"),
            speaker_boost=None if boost is None else bool(boost),
        )

    def once_window(self) -> OnceWindow | None:
        """Return the duplicate window this request asked for, or ``None``."""
        return OnceWindow(self.text, float(self.once)) if self.once > 0 else None

    def log_admitted(self) -> None:
        """Log that this request passed the call line and is being served."""
        logger.info("Synthesize: id=%r chars=%d", self.request_id, len(self.text))

    @classmethod
    async def parsed(
        cls, msg: dict[str, object], websocket: WebSocket
    ) -> Self | None:  # None: the client has been told why
        """Return the parsed request, answering the client when it is malformed.

        The connection stays open; the caller just ends the call on ``None``.
        """
        try:
            return cls.from_msg(msg, websocket)
        except ValueError as exc:
            # WireReply makes a gone-peer send a clean no-op, matching the siblings.
            await SpeechReply(websocket, str(msg.get("id", ""))).error(exc)
        return None

    async def filled(self, defaults: SpeechDefaults) -> SpeechRequest | None:
        """Return this request with its voice filled, or answer why it cannot be.

        A fault reading the held choice (a roster fetch, the store file) is a
        daemon fault; ``None`` means the client has been told and the call ends.
        """
        try:
            return await self.resolved(defaults)
        except ValueError as exc:
            await self._wire.error(exc)
        except Exception as exc:  # PY-EH-6 request-handler boundary: keep the socket
            logger.exception("Synthesize failed to read the voice choice")
            await self._wire.fault(exc)
        return None

    async def resolved(self, defaults: SpeechDefaults) -> SpeechRequest:
        """Return this request with its unset provider, model and voice filled.

        Raises:
            NoVoiceAvailableError: If a field is unset and no provider is usable.
        """
        return replace(self, spec=await defaults.fill(self.spec))

    async def synthesize(
        self,
        synthesis: SynthesisPipeline,
        *,
        # Runs before the error reply, so a retry the reply prompts cannot race
        # state the failure must undo (the synthesize handler's dedup entry).
        on_failure: Callable[[], None] = lambda: None,
    ) -> SynthesisOutcome | None:  # None: it failed, and the caller has been told
        """Synthesize this request to a file, replying with the error on failure.

        A failure replies through :meth:`fail`, so both handlers share one
        caller-error/fault split; only a daemon-side fault logs a traceback. F1
        and F7 never get here -- ``SessionSpec`` rejects them on the client --
        and F6 is a connection failure the client sees.
        """
        try:
            return await synthesis.synthesize_to_file(self.text, self.spec)
        except Exception as exc:
            if not isinstance(exc, SYNTHESIS_REJECTIONS):
                logger.exception("Synthesis failed for id=%r", self.request_id)
            on_failure()
            await self.fail(exc)
        return None

    async def fail(self, result: Exception | int) -> None:
        """Reply to a failed synthesis, or a direct play that exited nonzero.

        Invalid speech and known provider errors are diagnosable and
        caller-side, so they cross the wire verbatim through
        :meth:`WireReply.error` rather than getting laundered to "operation failed" by
        :meth:`fault` (design §3.5). Any other exception, or a nonzero exit
        code, is a daemon-side fault.
        """
        if isinstance(result, SYNTHESIS_REJECTIONS):
            await self._wire.error(result)
        elif isinstance(result, Exception):
            await self.fault(result)
        else:
            await self.fault(SafeFault.opaque(f"play_directly failed with rc={result}"))

    async def reply(self, payload: dict[str, object]) -> None:
        """Send a success reply with the request id and any ignored-rate warning.

        Routing through :class:`WireReply` gives this request the same id-stamped,
        disconnect-safe send the store handlers use, instead of a raw
        ``send_json`` that raises out of the handler when the client has left.
        """
        await self._wire.audio(self.spec, payload)

    async def reply_duplicate(self, hit: DedupHit) -> None:
        """Validate and acknowledge a duplicate without a synthesis advisory."""
        try:
            SpeechPreparation(self.text, self.spec).audio_request()
        except EmptyNormalizedTextError as exc:
            await self.fail(exc)
            return
        logger.info(
            "Dedup hit: id=%r text=%d chars %s",
            self.request_id,
            len(self.text),
            hit.log_text(),
        )
        await self._wire.send({**hit.done_frame(), **self.spec.spoken_with()})

    async def fault(self, fault: SafeFault | BaseException) -> None:
        """Audit a server-side OPERATIONAL failure and send a prefix-free frame.

        A failed synthesis or a nonzero direct-play exit is a daemon-side fault,
        not a client rejection, so it routes through :meth:`WireReply.fault` (the
        ERROR "operation failed" audit) -- matching the record handler's
        store-write fault -- never a WARNING "rejected op" that blames the client.
        The *fault* carries a prefix-free wire message and the raw log detail, so
        no absolute prefix reaches the client.
        """
        await self._wire.fault(fault)
