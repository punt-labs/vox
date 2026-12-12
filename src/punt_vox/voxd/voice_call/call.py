"""One Vox call: caller audio in, agent audio out, boss tools answered."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.voxd.log_text import LogText
from punt_vox.voxd.voice_agent.events import (
    AgentResponse,
    AgentResponseCorrection,
    AgentToolResponse,
    Audio,
    ClientToolCall,
    Interruption,
    UserTranscript,
)
from punt_vox.voxd.voice_agent.fault import ConvAIError
from punt_vox.voxd.voice_call.boss_tools import BossTools
from punt_vox.voxd.voice_call.call_log import CallLog
from punt_vox.voxd.voice_call.call_outcome import CallEnd, CallOutcome
from punt_vox.voxd.voice_call.handoff_tool import HandoffTool
from punt_vox.voxd.voice_call.heard_call import HeardCall
from punt_vox.voxd.voice_call.progress import CallProgress
from punt_vox.voxd.voice_call.tool_call_runner import ToolCallRunner

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable
    from contextlib import AbstractAsyncContextManager

    from punt_vox.voxd.voice_agent.contracts import SessionOptions
    from punt_vox.voxd.voice_agent.session import Conversation
    from punt_vox.voxd.voice_agent.trace import EventTrace
    from punt_vox.voxd.voice_call.call_outcome import CallState
    from punt_vox.voxd.voice_call.contracts import CallInput
    from punt_vox.voxd.voice_call.progress import ProgressEvents
    from punt_vox.voxd.voice_call.progress_types import WorkerProgress
    from punt_vox.voxd.voice_call.speaker import AgentSpeaker

    type Opener = Callable[..., AbstractAsyncContextManager[Conversation]]
    # Provision the agent and return its signed URL and the session options.
    type Dial = Callable[[], Awaitable[tuple[str, SessionOptions]]]

__all__ = ["VoiceAgentCall"]

logger = logging.getLogger(__name__)

# Failures a call can meet in normal operation (ConvAIError is a RuntimeError);
# anything else is logged as a bug.
_EXPECTED: Final = (OSError, ValueError, RuntimeError)
_UNSEALED: Final = "the handoff could not be sealed"
_HEARS_ITSELF: Final = (
    "[voxd, not the person] Your own voice is coming back through the "
    "microphone. Say once, in one short sentence, that you hear yourself, "
    "then stay silent and wait for the person."
)


@final
class VoiceAgentCall:
    """Run the conversation; workers it starts outlive it."""

    __slots__ = (
        "_audio",
        "_connected",
        "_conversation_id",
        "_ended_by",
        "_error",
        "_heard",
        "_hung_up_by",
        "_note_taker",
        "_notes",
        "_opener",
        "_progress",
        "_runner",
        "_speaker",
        "_state",
        "_tools",
        "_trace",
    )
    _tools: BossTools
    _note_taker: HandoffTool
    _progress: CallProgress
    _audio: CallInput
    _speaker: AgentSpeaker
    _trace: EventTrace
    _opener: Opener
    _state: CallState
    _conversation_id: str | None  # None until ElevenLabs accepts the session.
    _error: str | None  # None unless the call failed.
    _ended_by: CallEnd | None  # None until the call ended without failing.
    _connected: asyncio.Event
    _heard: HeardCall
    _runner: ToolCallRunner
    _hung_up_by: CallEnd | None  # Published as ended_by once the call is ended.
    _notes: list[str]  # Device losses that came after the call had failed.

    def __new__(
        cls,
        tools: BossTools,
        audio: CallInput,
        speaker: AgentSpeaker,
        *,
        trace: EventTrace,
        opener: Opener,
        progress: ProgressEvents,
        notes: HandoffTool | None = None,  # None: an unbriefed call takes no notes.
    ) -> Self:
        """Bind the call's tools, caller audio, speaker, trace and peer opener."""
        self = super().__new__(cls)
        self._tools, self._audio, self._speaker = tools, audio, speaker
        self._note_taker = notes if notes is not None else HandoffTool(None)
        self._progress = CallProgress(progress)
        self._trace = trace
        self._opener = opener
        self._state, self._conversation_id, self._error = "connecting", None, None
        self._ended_by = None
        self._connected = asyncio.Event()
        self._heard = HeardCall.for_input(audio)
        self._runner = ToolCallRunner(tools, trace)
        self._notes = []
        self._hung_up_by = None
        return self

    async def run(
        self,
        dial: Dial,
        covered: dict[str, int] | None = None,
        *,
        depart: Callable[[dict[str, int]], Awaitable[None]] | None = None,
    ) -> None:
        """Dial, then hold the call until it ends, fails, or is cancelled."""
        hung_up = False  # Only a remote hang-up lets the last reply play out.
        try:
            async with self._progress.subscribe() as queue:
                await self._converse(dial, queue, covered)
        except* EOFError:
            self._note_hang_up(CallEnd.PEER)
            hung_up = True
        except* ConvAIError as faults:
            # After the agent's end_call the provider closes the conversation;
            # that close is the agent hanging up, whatever close code it uses.
            if self._ended_by is CallEnd.AGENT:
                details = [str(fault) for fault in faults.exceptions]
                self._trace.record("note", "agent_end_close", {"faults": details})
                self._note_hang_up(CallEnd.AGENT)
                hung_up = True
            else:
                self.mark_failed(LogText.status_text(faults.exceptions[0]))
        except* Exception as failures:
            # The call is a background task: its failure is reported, not raised.
            failure = failures.exceptions[0]
            if not isinstance(failure, _EXPECTED):
                logger.exception("Voice call failed", exc_info=failure)
            self.mark_failed(LogText.status_text(failure))
        finally:
            await self._settle(depart, hung_up=hung_up)

    def cut_short(self) -> None:
        """Forget the agent's end_call acknowledgement: something else ends the call."""
        if self._state in {"connecting", "live"}:
            self._ended_by = None

    def _note_hang_up(self, ended_by: CallEnd) -> None:
        """Keep who hung up private: a live call names nobody but the agent."""
        if self._hung_up_by is None:
            self._hung_up_by = ended_by

    def _end(self) -> None:
        """Settle a non-final call as ended, now naming who hung up."""
        if self._state in {"connecting", "live"}:
            self._state = "ended"
            if self._ended_by is None:
                self._ended_by = self._hung_up_by

    async def _settle(
        self,
        depart: Callable[[dict[str, int]], Awaitable[None]] | None,
        *,
        hung_up: bool,
    ) -> None:
        """End the call: release the speaker, then depart, then play out a hang-up."""
        if not hung_up and self._state in {"connecting", "live"}:
            # The caller ended it, but the agent's end_call stays who ended it.
            self._state = "ended"
            if self._ended_by is None:
                self._ended_by = CallEnd.CALLER
        self._connected.set()
        try:
            if not hung_up:
                await self._speaker.close()
        finally:
            try:
                if depart is not None and self._conversation_id is not None:
                    await depart(self._progress.reported)
            finally:
                if hung_up:
                    await self._play_out()

    async def _play_out(self) -> None:
        """Let the last reply finish, then settle the call: ended, or failed."""
        # An error from finish() leaves the call non-final: only the launcher
        # settles it, so no client sees "ended" before "failed". A stop is not
        # an error: nobody settles a cancelled task, so it ends the call here.
        try:
            unplayed = await self._speaker.finish()
        except asyncio.CancelledError:
            self._end()
            raise
        if unplayed is None:
            self._end()
        elif self._state == "failed":
            self._notes.append(unplayed)  # the call's own failure stays the error
        else:
            self.mark_failed(unplayed)

    async def _converse(
        self,
        dial: Dial,
        queue: asyncio.Queue[WorkerProgress],
        covered: dict[str, int] | None,
    ) -> None:
        signed_url, options = await dial()
        async with self._opener(signed_url, options, trace=self._trace) as conv:
            self._conversation_id = conv.metadata.conversation_id
            CallLog.live(self._conversation_id)
            self._state = "live"
            self._note_taker.go_live()
            self._connected.set()
            async with asyncio.TaskGroup() as group:
                group.create_task(self._pump(conv))
                group.create_task(self._relay(conv, queue, covered))
                group.create_task(self._listen(conv, group))

    def is_winding_down(self) -> bool:
        """Return whether the peer has closed a call that has yet to settle.

        What is left is the last reply playing out and the departure being
        saved, which a time limit must let finish. The agent's end_call
        acknowledgement alone is not a close: the provider may keep the
        conversation open, and then only the limit can end the call.
        """
        return self._state in {"connecting", "live"} and self._hung_up_by is not None

    async def connected(self) -> None:
        """Return once the conversation is live or has already ended."""
        await self._connected.wait()

    def mark_failed(self, error: str) -> None:
        """Keep the failure for status replies; a failure is nobody's hang-up."""
        self._state, self._error, self._ended_by = "failed", error, None

    def mark_ended(self) -> None:
        """End a call whose task was cancelled before :meth:`run` ever began.

        Nothing was dialled and nothing is held by the call itself, so the
        only work is the terminal state a status reply reports.
        """
        self._state, self._ended_by = "ended", CallEnd.CALLER
        self._connected.set()

    def seal_handoff(self) -> None:
        """Seal the call's handoff once the call is final; unbriefed calls have none.

        Raises:
            ValueError: When the call has not ended or failed yet.
        """
        if self._state in {"connecting", "live"}:
            raise ValueError("the call has not ended")
        self._note_taker.seal(self.outcome())

    def seal_handoff_failed(self) -> None:
        """Seal the handoff partial when sealing it normally failed."""
        self._note_taker.seal(CallOutcome("failed", _UNSEALED, self._runner.answered))

    def outcome(self) -> CallOutcome:
        """Return the call's state, failure reason, tool call count and who ended it."""
        return CallOutcome(
            self._state, self._error, self._runner.answered, self._ended_by
        )

    def status(self) -> dict[str, object]:
        """Return the call's state, whole transcript and every tool call."""
        status: dict[str, object] = {
            "state": self._state,
            "conversation_id": self._conversation_id,
            "error": self._error,
            "notes": [*self._speaker.notes, *self._notes],
            "ended_by": None if self._ended_by is None else self._ended_by.value,
            "replayed_tool_calls": self._tools.replayed,
            "transcript": self._heard.turns(),
            "tool_calls": self._runner.history(),
        }
        if (handoff := self._note_taker.wire()) is not None:
            status["handoff"] = handoff
        return status

    async def _pump(self, conv: Conversation) -> None:
        muted = 0  # Chunks held back since the last one sent: counted, never heard.
        try:
            async with self._until_closed("caller_audio"):
                async for pcm in self._audio.chunks():
                    sent = self._heard.admits(pcm)
                    muted += 1 - len(sent)  # held counts once; released were counted
                    if not sent:
                        continue
                    if muted:
                        self._note_muted(muted)
                        muted = 0
                    for chunk in sent:
                        await conv.send_audio(chunk)
        finally:
            if muted:
                self._note_muted(muted)

    def _note_muted(self, chunks: int) -> None:
        """Trace how many caller chunks the loop mute held back."""
        self._trace.record("note", "caller_audio_muted", {"chunks": chunks})

    async def _relay(
        self,
        conv: Conversation,
        queue: asyncio.Queue[WorkerProgress],
        covered: dict[str, int] | None,
    ) -> None:
        async with self._until_closed("worker_progress"):
            await self._progress.run(conv, queue, covered)

    @asynccontextmanager
    async def _until_closed(self, writer: str) -> AsyncGenerator[None]:
        """Stop a writer when the peer closes under it; the listener ends the call.

        A send that fails because the peer closed is not the call's end. The
        frames the agent sent before closing, its end_call acknowledgement
        among them, are still queued for the listener, which reaches the
        close itself. A writer's failure cancelling the listener would drop
        them, and the call would end as a peer hang-up instead.
        """
        try:
            yield
        except (EOFError, ConvAIError) as exc:
            self._trace.record("note", f"{writer}_stopped", {"reason": str(exc)})

    async def _listen(self, conv: Conversation, group: asyncio.TaskGroup) -> None:
        # A close is noted here, where the listener finds it and before the task
        # group unwinds, so a time limit landing during the unwind still lets
        # the last reply play out.
        try:
            await self._hear_events(conv, group)
        except EOFError:
            self._note_hang_up(CallEnd.PEER)
            raise
        except ConvAIError:
            # Only a close after the agent's end_call is a hang-up; any other
            # fault is a failure, which nothing plays out.
            if self._ended_by is CallEnd.AGENT:
                self._note_hang_up(CallEnd.AGENT)
            raise

    async def _hear_events(self, conv: Conversation, group: asyncio.TaskGroup) -> None:
        while True:
            match await conv.receive():
                case Audio() as audio:
                    self._progress.activity()
                    await self._heard.play(self._speaker, audio)
                case Interruption(event_id=event_id):
                    await self._interrupted(event_id)
                case ClientToolCall() as call:
                    self._speaker.note_tool_call()
                    group.create_task(self._runner.answer(conv, call))
                case (
                    UserTranscript()
                    | AgentResponse()
                    | AgentResponseCorrection() as turn
                ):
                    await self._hear(conv, turn)
                case AgentToolResponse() as ack:
                    self._acknowledged(ack)

    async def _interrupted(self, event_id: int) -> None:
        """Cut the agent's reply; trace an interruption that was its own echo."""
        if reason := await self._heard.interrupt(self._speaker, event_id):
            self._trace.record("note", "interruption_absorbed", {"reason": reason})

    async def _hear(
        self,
        conv: Conversation,
        turn: UserTranscript | AgentResponse | AgentResponseCorrection,
    ) -> None:
        """Keep a turn of the exchange; an echo of the agent is not the caller's."""
        match turn:
            case AgentResponse():
                self._heard.hear_agent(turn)
            case AgentResponseCorrection():
                self._heard.hear_correction(turn)
            case UserTranscript() if self._heard.hear_caller(turn):
                self._progress.activity()
            case UserTranscript():
                # An echo of the agent: how it matched, never what was said.
                self._trace.record(
                    "note", "echo_transcript", self._heard.last_match.wire()
                )
        if self._heard.take_notice():
            self._trace.record(
                "note", "echo_loop_found", {"echoes": self._heard.echoes}
            )
            # A closed peer is the listener's to find, like the other writers'.
            async with self._until_closed("echo_notice"):
                await conv.send_text(_HEARS_ITSELF)

    def _acknowledged(self, ack: AgentToolResponse) -> None:
        """Note end_call, the agent's hang-up."""
        if ack.ends_call:
            self._ended_by = CallEnd.AGENT
            self._trace.record(
                "note", "agent_end_call", {"tool_call_id": ack.tool_call_id}
            )
