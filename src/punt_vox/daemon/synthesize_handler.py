"""Handle WebSocket requests to synthesize speech for playback."""

from __future__ import annotations

import asyncio
import logging
from contextlib import ExitStack
from typing import TYPE_CHECKING, Self

from punt_vox.daemon.call_line import CallDroppedError, CallLine
from punt_vox.daemon.dedup import OnceDedup
from punt_vox.daemon.dedup.once_window import OnceWindow
from punt_vox.daemon.outcome_discard import OutcomeDiscard
from punt_vox.daemon.playback import PlaybackItem, PlaybackQueue
from punt_vox.daemon.speech_request import SpeechRequest
from punt_vox.daemon.synthesis import (
    LOCAL_PROVIDERS,
    SynthesisPipeline,
)
from punt_vox.daemon.synthesize_intake import SynthesizeIntake
from punt_vox.daemon.types import MessageHandler

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

    from punt_vox.daemon.call_line import Admission
    from punt_vox.daemon.voice_selection.speech_defaults import SpeechDefaults

__all__ = ["SynthesizeHandler"]

logger = logging.getLogger(__name__)


class SynthesizeHandler(MessageHandler):
    """Handle 'synthesize' WebSocket messages: TTS + enqueue playback."""

    __slots__ = ("_call_line", "_intake", "_once_dedup", "_playback", "_synthesis")

    _call_line: CallLine
    _intake: SynthesizeIntake
    _once_dedup: OnceDedup
    _playback: PlaybackQueue
    _synthesis: SynthesisPipeline

    def __new__(
        cls,
        *,
        synthesis: SynthesisPipeline,
        playback: PlaybackQueue,
        once_dedup: OnceDedup,
        call_line: CallLine,
        defaults: SpeechDefaults,
    ) -> Self:
        """Create a synthesize handler that yields to a live call on ``call_line``.

        An unset provider, model or voice in a request comes from *defaults*.
        """
        self = super().__new__(cls)
        self._call_line = call_line
        self._intake = SynthesizeIntake(defaults)
        self._synthesis = synthesis
        self._playback = playback
        self._once_dedup = once_dedup
        return self

    @classmethod
    def standard(
        cls,
        *,
        synthesis: SynthesisPipeline,
        playback: PlaybackQueue,
        call_line: CallLine,
        defaults: SpeechDefaults,
    ) -> Self:
        """Create the daemon's handler, with a dedup window of its own."""
        return cls(
            synthesis=synthesis,
            playback=playback,
            once_dedup=OnceDedup(),
            call_line=call_line,
            defaults=defaults,
        )

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Synthesize speech and enqueue for playback."""
        # Malformed input gets an id-stamped reply without closing the connection.
        parsed = await SynthesizeIntake.parsed(msg, websocket)
        if parsed is None:
            return

        # The drop decision comes before the defaults fill: a request a live call
        # refuses must be dropped whatever this host can speak with.
        admission = self._call_line.admit()
        if admission.declined(f"speech id={parsed.request_id!r}"):
            await parsed.reply(self._call_line.declined_reply())
            return

        req = await self._intake.filled(parsed)
        if req is None:
            return
        await self._dispatch(req, admission)

    async def _dispatch(self, req: SpeechRequest, admission: Admission) -> None:
        """Play a local provider directly, else synthesize to a file and enqueue."""
        with ExitStack() as reservation:
            if req.once > 0:
                window = OnceWindow(req.text, float(req.once))
                hit = self._once_dedup.check_and_record(window)
                if hit is not None:
                    await req.reply_duplicate(hit)
                    return
                reservation.callback(self._once_dedup.rollback_for(window))

            logger.info("Synthesize: id=%r chars=%d", req.request_id, len(req.text))
            if await self._play_local(req, reservation, admission):
                return
            await self._synthesize_and_enqueue(req, reservation, admission)

    async def _play_local(
        self, req: SpeechRequest, reservation: ExitStack, admission: Admission
    ) -> bool:
        """Play a local provider (espeak/say) straight to the device.

        Return True when the request was fully handled (a terminal reply was
        sent); False when no local path applied and the caller should fall
        through to file synthesis.
        """
        if req.spec.provider not in LOCAL_PROVIDERS:
            return False
        result = await self._synthesis.try_direct_play(
            req.text,
            req.spec,
            admission=admission,
            record_result=self._playback.record,
        )
        if result is None:
            return False
        await self._answer_direct_play(req, reservation, result)
        return True

    @staticmethod
    async def _answer_direct_play(
        req: SpeechRequest, reservation: ExitStack, result: int | Exception
    ) -> None:
        """Send the terminal reply for a direct play that ran or was dropped."""
        if result == 0:
            reservation.pop_all()
            await req.reply({"type": "done"})
            return
        reservation.close()
        if isinstance(result, CallDroppedError):
            await req.reply(CallLine.declined_reply())
        else:
            await req.fail(result)

    async def _synthesize_and_enqueue(
        self, req: SpeechRequest, reservation: ExitStack, admission: Admission
    ) -> None:
        """Synthesize to a file, enqueue it, and drive the playing/done replies."""
        outcome = await req.synthesize(self._synthesis, on_failure=reservation.close)
        if outcome is None:
            return

        # `cached` rides the 'playing' response (the client's terminal).
        item = PlaybackItem(
            path=outcome.path,
            request_id=req.request_id,
            notify=asyncio.Event(),
            admission=admission,
            discard=OutcomeDiscard(outcome).now,
            on_failure=reservation.pop_all().close,
        )
        try:
            await self._playback.enqueue(item)
        except BaseException:
            item.finish("playback was not queued")
            raise
        await self._answer(req, item, cached=outcome.cached)

    @staticmethod
    async def _answer(req: SpeechRequest, item: PlaybackItem, *, cached: bool) -> None:
        """Acknowledge the request, then send the terminal frame or the drop notice.

        A drop after "queued" reaches no client, so it is logged.
        """
        state = await item.acknowledge(
            "speech", lambda kind: req.reply({"type": kind, "cached": cached})
        )
        if item.turn.outcome == "failed":
            await req.fail(RuntimeError("speech did not play"))
            return
        if item.turn.outcome != "dropped":
            await req.reply({"type": "done"})
            return
        if state == "pending":
            logger.warning(
                "speech %r was queued, then dropped by a call", req.request_id
            )
        await req.reply(CallLine.declined_reply())
