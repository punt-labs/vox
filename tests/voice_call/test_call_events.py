from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
from array import array
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast
from unittest.mock import ANY, AsyncMock, MagicMock

import pytest

from punt_vox.daemon.conversation_mode.audio_chunk import AudioChunk
from punt_vox.daemon.pcm_output import OutputDeviceLostError
from punt_vox.daemon.sounddevice_import import SoundDeviceImport
from punt_vox.daemon.voice_agent import Conversation
from punt_vox.daemon.voice_agent.contracts import SessionOptions
from punt_vox.daemon.voice_agent.events import (
    AgentResponse,
    AgentResponseCorrection,
    AgentToolResponse,
    Audio,
    ClientToolCall,
    Interruption,
    Metadata,
    Ping,
    UserTranscript,
)
from punt_vox.daemon.voice_agent.fault import ConvAIError
from punt_vox.daemon.voice_agent.trace import EventTrace
from punt_vox.daemon.voice_call.agent_link import AgentLink
from punt_vox.daemon.voice_call.boss_tools import BossTools
from punt_vox.daemon.voice_call.call import VoiceAgentCall
from punt_vox.daemon.voice_call.handoff_tool import HandoffTool
from punt_vox.daemon.voice_call.mic_input import MicInput
from punt_vox.daemon.voice_call.progress import ProgressEvents
from punt_vox.daemon.voice_call.speaker import AgentSpeaker
from punt_vox.daemon.voice_call.tool_call_runner import ToolCallRunner

from .fakes import FakePlayback, FakeWorkers, LatePlayback, payload

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator

    from punt_vox.daemon.conversation_mode.mic_audio_source import MicAudioSource
    from punt_vox.daemon.playback import PlaybackQueue
    from punt_vox.daemon.voice_call.agent_link import Opener
    from punt_vox.daemon.voice_call.contracts import CallInput


class _Silent:
    is_microphone = True

    def open(self) -> None:
        pass

    async def chunks(self) -> AsyncIterator[bytes]:
        silence: tuple[bytes, ...] = ()
        for pcm in silence:
            yield pcm

    def close(self) -> None:
        pass


class _Scripted(_Silent):
    is_microphone = False


class _DeadMicSource:
    """A MicAudioSource double: the macOS denied capture, zeros without end."""

    def open(self) -> _DeadMicSource:
        return self

    async def chunks(self) -> AsyncGenerator[AudioChunk]:
        while True:
            await asyncio.sleep(0)
            yield AudioChunk(pcm=bytes(640), duration_s=0.02)

    def close(self) -> None:
        pass


def _dead_mic() -> MicInput:
    mic = MicInput(cast("MicAudioSource", _DeadMicSource()), "headset")
    mic.open()
    return mic


class _Peer:
    """Play back a fixed run of events, then hang up."""

    def __init__(self, events: list[object]) -> None:
        self.metadata = Metadata("conv_1", "pcm_16000", "pcm_16000")
        self._events = events
        self.results: list[str] = []

    async def receive(self) -> object:
        await asyncio.sleep(0.01)  # lets a dispatched tool call finish
        if not self._events:
            raise EOFError
        event = self._events.pop(0)
        if isinstance(event, Exception):  # The transport failing under the call.
            raise event
        return event

    async def send_audio(self, pcm: bytes) -> None:
        del pcm

    async def send_tool_result(
        self, tool_call_id: str, result: str, *, is_error: bool
    ) -> None:
        del is_error
        self.results.append(tool_call_id + result)


def _call(
    peer: _Peer,
    audio: CallInput | None = None,
    speaker: AgentSpeaker | None = None,  # None: a speaker over a fake playback.
    trace: EventTrace | None = None,  # None: a recording double nobody reads.
) -> VoiceAgentCall:
    """Build a call on ``peer``; ``audio`` None sends no caller audio at all."""

    @asynccontextmanager
    async def opener(
        url: str, options: SessionOptions, *, trace: EventTrace
    ) -> AsyncGenerator[_Peer]:
        del url, options, trace
        yield peer

    workers = FakeWorkers()
    return VoiceAgentCall(
        BossTools(workers, workers),
        audio if audio is not None else _Silent(),
        speaker or AgentSpeaker(cast("PlaybackQueue", FakePlayback())),
        link=AgentLink(
            cast("Opener", opener),
            trace if trace is not None else MagicMock(spec=EventTrace),
            HandoffTool(None),
        ),
        progress=ProgressEvents(),
    )


async def _dial() -> tuple[str, SessionOptions]:
    return "ws://peer", SessionOptions("prompt", ())


def _receipt_call(
    stream: io.StringIO | None = None,
) -> tuple[VoiceAgentCall, FakeWorkers, io.StringIO]:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234", prompt_epoch=4)]
    stream = io.StringIO() if stream is None else stream
    call = VoiceAgentCall(
        BossTools(workers, workers),
        _Silent(),
        AgentSpeaker(cast("PlaybackQueue", FakePlayback())),
        link=AgentLink(Conversation.open, EventTrace(stream), HandoffTool(None)),
        progress=ProgressEvents(),
    )
    return call, workers, stream


async def test_permission_receipt_trace_keeps_prompt_but_not_words() -> None:
    call, _, stream = _receipt_call()
    await call._runner.answer(
        AsyncMock(spec=Conversation),
        ClientToolCall(
            "approval",
            "steer_worker",
            {
                "worker_id": "abcd1234",
                "words": "private spoken answer",
                "choice": "approve",
                "prompt_seq": 4,
            },
            expects_response=True,
        ),
    )
    trace = json.loads(stream.getvalue())
    assert trace["type"] == "worker_steer_receipt"
    assert trace["detail"]["choice"] == "approve"
    assert trace["detail"]["prompt_seq"] == 4
    assert trace["detail"]["heard"] is True
    assert "private spoken answer" not in stream.getvalue()


async def test_ordinary_steer_rejects_a_prompt_sequence_without_a_receipt() -> None:
    call, workers, stream = _receipt_call()
    conv = AsyncMock(spec=Conversation)
    await call._runner.answer(
        conv,
        ClientToolCall(
            "ordinary",
            "steer_worker",
            {
                "worker_id": "abcd1234",
                "words": "Continue.",
                "prompt_seq": "private spoken answer",
            },
            expects_response=True,
        ),
    )
    assert stream.getvalue() == ""
    assert workers.steered == []
    conv.send_tool_result.assert_awaited_once()
    assert conv.send_tool_result.call_args.kwargs["is_error"] is True
    assert "prompt_seq requires choice" in conv.send_tool_result.call_args.args[1]


async def test_ordinary_receipt_trace_has_no_prompt_sequence() -> None:
    call, _, stream = _receipt_call()
    await call._runner.answer(
        AsyncMock(spec=Conversation),
        ClientToolCall(
            "ordinary",
            "steer_worker",
            {"worker_id": "abcd1234", "words": "Continue."},
            expects_response=True,
        ),
    )
    trace = json.loads(stream.getvalue())
    assert trace["detail"]["choice"] is None
    assert "prompt_seq" not in trace["detail"]
    assert trace["detail"]["heard"] is True


async def test_reissued_steer_ids_share_a_prompt_but_not_the_next_prompt() -> None:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234", prompt_epoch=4)]
    call = VoiceAgentCall(
        BossTools(workers, workers),
        _Silent(),
        AgentSpeaker(cast("PlaybackQueue", FakePlayback())),
        link=AgentLink(
            Conversation.open, MagicMock(spec=EventTrace), HandoffTool(None)
        ),
        progress=ProgressEvents(),
    )
    conv = AsyncMock(spec=Conversation)
    words: dict[str, object] = {"worker_id": "abcd1234", "words": "Continue."}
    for identity in ("interrupted", "reissued"):
        await call._runner.answer(
            conv, ClientToolCall(identity, "steer_worker", words, expects_response=True)
        )
    assert workers.steered == [("abcd1234", "Continue.", False)]
    workers.known = [payload("abcd1234", prompt_epoch=9)]
    await call._runner.answer(
        conv,
        ClientToolCall("next-prompt", "steer_worker", words, expects_response=True),
    )
    assert workers.steered == [
        ("abcd1234", "Continue.", False),
        ("abcd1234", "Continue.", False),
    ]
    assert [entry.args[0] for entry in conv.send_tool_result.await_args_list] == [
        "interrupted",
        "reissued",
        "next-prompt",
    ]


async def test_the_transcript_keeps_both_sides_and_ignores_other_events() -> None:
    peer = _Peer(
        [
            UserTranscript("start a worker", None),
            AgentResponse("on it", None, "r1"),
            AgentResponseCorrection("on it", "on", 1, "r0"),  # not in the history
            ClientToolCall("t1", "list_workers", {}, expects_response=False),
            Ping(2),
        ]
    )
    call = _call(peer)
    await call.run(_dial)
    status = call.status()
    assert status["state"] == "ended"
    assert status["transcript"] == [
        {"role": "user", "text": "start a worker"},
        {"role": "agent", "text": "on it"},
    ]
    assert status["tool_calls"] == [
        {"tool": "list_workers", "arguments": {}, "error": False}
    ]
    assert peer.results == []  # the agent asked for no answer


async def test_an_unexpected_failure_is_logged_and_reported(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def broken() -> tuple[str, SessionOptions]:
        raise KeyError("agent_id")

    call = _call(_Peer([]))
    await call.run(broken)
    assert call.status()["state"] == "failed"
    assert "agent_id" in str(call.status()["error"])
    assert "Voice call failed" in caplog.text


async def test_an_incomplete_install_mid_call_is_logged_as_an_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A broken install is not a device condition: the operator must see it in
    # vox.log with its cause, not only as the call's failed status.
    message = (
        "the vox install is incomplete: the PortAudio library is missing"
        " (PortAudio library not found); re-run install.sh"
    )

    async def broken() -> tuple[str, SessionOptions]:
        with SoundDeviceImport():
            raise OSError("PortAudio library not found")

    call = _call(_Peer([]))
    await call.run(broken)
    assert call.status()["state"] == "failed"
    assert message in str(call.status()["error"])
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert [r.getMessage() for r in errors] == [message]
    assert errors[0].exc_info is not None


async def test_a_live_call_logs_its_conversation_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    call = _call(_Peer([]))
    with caplog.at_level(logging.INFO, logger="punt_vox.daemon.voice_call.call_log"):
        await call.run(_dial)
    assert "Call live: conversation conv_1" in [r.message for r in caplog.records]


async def test_only_a_tool_call_inside_a_turn_begins_an_utterance() -> None:
    """The order of call-cac9b0c7: tool call, audio, agent_response, more audio.

    The agent_response lands in the audio that resumes after the tool pause,
    where the buffer is shallow: marking it would turn a stall into a pause.
    """
    playback = FakePlayback()
    peer = _Peer(
        [
            Audio(b"a", 79),
            ClientToolCall("t1", "list_workers", {}, expects_response=False),
            Audio(b"b", 79),
            Audio(b"c", 79),
            AgentResponse("and then", 79, "r2"),
            Audio(b"d", 79),
        ]
    )
    speaker = AgentSpeaker(cast("PlaybackQueue", playback))
    await _call(peer, speaker=speaker).run(_dial)
    assert playback.sinks[0].starts == [True, True, False, False]


async def test_each_tool_call_is_logged_with_its_outcome(
    caplog: pytest.LogCaptureFixture,
) -> None:
    peer = _Peer(
        [
            ClientToolCall("t1", "list_workers", {}, expects_response=True),
            ClientToolCall("t2", "start_worker", {"task": " "}, expects_response=True),
            ClientToolCall("t3", "no_such_tool", {}, expects_response=False),
        ]
    )
    call = _call(peer)
    with caplog.at_level(logging.INFO, logger="punt_vox.daemon.voice_call.call_log"):
        await call.run(_dial)
    lines = [r.message for r in caplog.records if r.message.startswith("Call tool")]
    assert lines == [
        "Call tool list_workers: ok",
        "Call tool start_worker: error task must be a non-empty string",
        "Call tool unknown: error unknown tool no_such_tool",
    ]
    assert call.outcome().tool_calls == 3


@pytest.mark.parametrize(
    ("wire", "failure"),
    [("not json", "JSONDecodeError"), ("{}", "ValueError"), ("[]", "ValueError")],
)
async def test_an_unreadable_tool_error_reply_does_not_end_the_call(
    caplog: pytest.LogCaptureFixture, wire: str, failure: str
) -> None:
    """A runner error the wire cannot parse is answered, not raised into the group.

    Valid JSON of the wrong shape counts: a missing key or a list must not
    raise a KeyError or TypeError past the one ValueError the call contains.
    """

    class _BrokenTools:
        replayed = 0

        async def answer(
            self, name: str, arguments: dict[str, object]
        ) -> tuple[str, bool]:
            del name, arguments
            return wire, True

    peer = _Peer([ClientToolCall("t1", "list_workers", {}, expects_response=True)])
    call = _call(peer)
    call._runner = ToolCallRunner(
        cast("BossTools", _BrokenTools()), MagicMock(spec=EventTrace)
    )
    with caplog.at_level(logging.INFO, logger="punt_vox.daemon.voice_call.call_log"):
        await call.run(_dial)
    assert call.status()["state"] == "ended"
    assert call.status()["error"] is None
    assert peer.results == ['t1{"error": "tool reply was unreadable"}']
    assert call.status()["tool_calls"] == [
        {"tool": "list_workers", "arguments": {}, "error": True}
    ]
    lines = [r.message for r in caplog.records if r.message.startswith("Call tool")]
    assert lines == [
        f"Call tool list_workers: unreadable error reply ({failure})",
        "Call tool list_workers: error tool reply was unreadable",
    ]


async def test_a_silent_microphone_fails_the_live_call_naming_the_remedies(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _OpenLine(_Peer):
        """A peer that never hangs up: only the caller's side can end the call."""

        async def receive(self) -> object:
            await asyncio.sleep(3600)
            raise EOFError

    call = _call(_OpenLine([]), _dead_mic())
    with caplog.at_level(logging.WARNING, logger="punt_vox.daemon.voice_call"):
        async with asyncio.timeout(10):
            await call.run(_dial)
    status = call.status()
    assert status["state"] == "failed"
    error = str(status["error"])
    assert error.startswith("no microphone signal")
    assert "System Settings > Privacy & Security > Microphone" in error
    assert "terminal" in error
    assert call.outcome().error == error
    assert "Voice call failed" not in caplog.text  # an expected failure, not a bug


async def test_a_silence_failure_still_closes_the_speaker_and_departs() -> None:
    class _OpenLine(_Peer):
        async def receive(self) -> object:
            await asyncio.sleep(3600)
            raise EOFError

    speaker = AsyncMock(spec=AgentSpeaker)
    departures: list[dict[str, int]] = []

    async def depart(reported: dict[str, int]) -> None:
        departures.append(reported)

    call = _call(
        _OpenLine([]),
        _dead_mic(),
        speaker=speaker,
    )
    async with asyncio.timeout(10):
        await call.run(_dial, depart=depart)
    assert call.status()["state"] == "failed"
    speaker.close.assert_awaited_once_with()
    speaker.finish.assert_not_awaited()
    assert departures == [{}]


async def test_the_outcome_counts_every_tool_call() -> None:
    call = _call(_Peer([]))
    conv = AsyncMock(spec=Conversation)
    for n in range(25):
        await call._runner.answer(
            conv, ClientToolCall(f"t{n}", "list_workers", {}, expects_response=False)
        )
    assert str(call.outcome()) == "connecting, 25 tool calls"


_END_CALL = AgentToolResponse("end_1", False, "end_call", "system")


async def test_a_peer_close_that_meets_another_fault_still_fails_the_call() -> None:
    """The group holds an EOFError and an ordinary error: the failure stands."""

    class _ResettingPeer(_Peer):
        async def send_audio(self, pcm: bytes) -> None:
            del pcm
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:  # the socket breaks as the peer closes
                msg = "connection reset"
                raise OSError(msg) from None

    call = _call(_ResettingPeer([]), audio=_OneChunk())
    await call.run(_dial)
    status = call.status()
    assert status["state"] == "failed"
    assert "connection reset" in str(status["error"])
    assert status["ended_by"] is None


async def test_a_group_of_a_peer_close_and_a_send_fault_fails_the_call() -> None:
    """A tool answer still sending when the peer closes: both reach the group."""

    async def dial() -> tuple[str, SessionOptions]:
        msg = "send failed"
        raise ExceptionGroup("tasks", [EOFError(), ConvAIError(msg)])

    call = _call(_Peer([]))
    await call.run(dial)
    status = call.status()
    assert (status["state"], status["error"]) == ("failed", "send failed")
    assert status["ended_by"] is None


async def test_a_release_error_during_play_out_is_never_seen_as_ended() -> None:
    """A client stops following at "ended": a failing release must not show it."""

    class _BrokenSpeaker:
        notes: tuple[str, ...] = ()

        async def play(self, audio: Audio) -> None:
            del audio

        def note_tool_call(self) -> None:
            pass

        async def interrupt(self, event_id: int) -> None:
            del event_id

        async def close(self) -> None:
            pass

        async def finish(self) -> str | None:
            msg = "PortAudio release failed"
            raise RuntimeError(msg)

    call = _call(_Peer([]), speaker=cast("AgentSpeaker", _BrokenSpeaker()))
    with pytest.raises(RuntimeError, match="release failed"):
        await call.run(_dial)
    assert call.status()["state"] in {"connecting", "live"}


async def test_a_failure_after_the_agents_end_call_is_nobodys_hang_up() -> None:
    """C12 in docs/voice-call.tex: a failed call names nobody as who ended it.

    The agent's end_call sets the attribution while the call is live; a
    transport failure before the close is still a failure, not its hang-up.
    """
    call = _call(_Peer([_END_CALL, OSError("device lost")]))
    assert call.status()["ended_by"] is None
    await call.run(_dial)
    status = call.status()
    assert status["state"] == "failed"
    assert status["ended_by"] is None
    assert str(call.outcome()) == "failed, 0 tool calls"


async def test_a_stop_after_the_agents_end_call_is_still_the_agents_hang_up() -> None:
    """C12 in docs/voice-call.tex: the agent's end_call survives any later end.

    The caller cancelling the call after the acknowledgement, before the
    provider's close arrives, does not take the attribution from the agent.
    """

    class _HoldingPeer(_Peer):
        async def receive(self) -> object:
            if self._events:
                return await super().receive()
            await asyncio.Event().wait()  # The close never comes.
            raise AssertionError  # pragma: no cover

    call = _call(_HoldingPeer([_END_CALL]))
    task = asyncio.create_task(call.run(_dial))
    async with asyncio.timeout(20):
        while call.status()["ended_by"] != "agent":
            await asyncio.sleep(0.01)
    assert call.status()["state"] == "live"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    status = call.status()
    assert status["state"] == "ended"
    assert status["ended_by"] == "agent"
    assert str(call.outcome()) == "ended by agent, 0 tool calls"


class _OneChunk:
    """Caller audio of one chunk, enough for the pump to send once."""

    is_microphone = True

    def open(self) -> None:
        pass

    async def chunks(self) -> AsyncIterator[bytes]:
        yield bytes(640)

    def close(self) -> None:
        pass


async def test_a_send_that_meets_the_peers_close_stops_the_pump_not_the_call() -> None:
    """A writer's failure on the closed socket is noted; the listener ends the call.

    The frames the agent sent before closing, its end_call acknowledgement
    among them, still reach the listener, so the call ends by the agent.
    """

    class _ClosedPeer(_Peer):
        async def send_audio(self, pcm: bytes) -> None:
            del pcm
            msg = "ElevenLabs WebSocket send failed (closed)"
            raise ConvAIError(msg)

    trace = MagicMock(spec=EventTrace)
    call = _call(
        _ClosedPeer([UserTranscript("goodbye", None), _END_CALL]),
        audio=_OneChunk(),
        trace=trace,
    )
    await call.run(_dial)
    status = call.status()
    assert status["state"] == "ended"
    assert status["ended_by"] == "agent"
    assert status["transcript"] == [{"role": "user", "text": "goodbye"}]
    trace.record.assert_any_call(
        "note",
        "caller_audio_stopped",
        {"reason": "ElevenLabs WebSocket send failed (closed)"},
    )


def _worker_call(events: list[object]) -> tuple[VoiceAgentCall, _Peer, FakeWorkers]:
    workers = FakeWorkers()
    workers.known = [payload("abcd1234")]
    peer = _Peer(events)

    @asynccontextmanager
    async def opener(
        url: str, options: SessionOptions, *, trace: EventTrace
    ) -> AsyncGenerator[_Peer]:
        del url, options, trace
        yield peer

    call = VoiceAgentCall(
        BossTools(workers, workers),
        _Silent(),
        AgentSpeaker(cast("PlaybackQueue", FakePlayback())),
        link=AgentLink(
            cast("Opener", opener), MagicMock(spec=EventTrace), HandoffTool(None)
        ),
        progress=ProgressEvents(),
    )
    return call, peer, workers


async def test_a_start_after_a_tool_response_from_outside_voxd_runs_at_once() -> None:
    call, peer, workers = _worker_call(
        [
            AgentToolResponse("a1", False, "exa_search", "webhook"),
            ClientToolCall("t1", "start_worker", {"task": "fix x"}, True),
        ]
    )
    await call.run(_dial)
    assert "awaiting_confirmation" not in peer.results[0]
    assert workers.started == [("fix x", "/repo")]


async def test_a_steers_words_are_not_traced() -> None:
    stream = io.StringIO()
    workers = FakeWorkers()
    workers.known = [payload("abcd1234", prompt_epoch=4)]
    call = VoiceAgentCall(
        BossTools(workers, workers),
        _Silent(),
        AgentSpeaker(cast("PlaybackQueue", FakePlayback())),
        link=AgentLink(Conversation.open, EventTrace(stream), HandoffTool(None)),
        progress=ProgressEvents(),
    )
    await call._runner.answer(
        AsyncMock(spec=Conversation),
        ClientToolCall(
            "s1",
            "steer_worker",
            {"worker_id": "abcd1234", "words": "private words"},
            expects_response=True,
        ),
    )
    assert "private words" not in stream.getvalue()


async def test_search_arguments_are_not_kept_in_the_call_status() -> None:
    call, _, _ = _worker_call(
        [ClientToolCall("t1", "search_web", {"query": "my private thing"}, True)]
    )
    await call.run(_dial)
    shown = call.status()["tool_calls"]
    assert shown == [{"tool": "search_web", "arguments": {}, "error": True}]


async def test_a_provisioning_failure_note_reaches_the_call_status() -> None:
    async def provisioning_failed() -> tuple[str, SessionOptions]:
        failure = ConvAIError("ElevenLabs POST /tools failed (ReadTimeout)")
        failure.add_note(
            "registration not restored; still on ElevenLabs and unrecorded: "
            "agents [], tools ['tool_alarm']"
        )
        raise failure

    call = _call(_Peer([]))
    await call.run(provisioning_failed)
    error = str(call.status()["error"])
    assert error.startswith("ElevenLabs POST /tools failed (ReadTimeout)")
    assert "tools ['tool_alarm']" in error
    assert call.outcome().error == error


async def test_worker_status_trace_keeps_state_and_activity_but_not_failure_text() -> (
    None
):
    call, workers, stream = _receipt_call()
    workers.known = [
        payload(
            "abcd1234",
            in_flight_tool="Read",
            active_files=["a.py"],
            open_failure={"tool": "Bash", "result": "private failure text"},
        )
    ]
    await call._runner.answer(
        AsyncMock(spec=Conversation),
        ClientToolCall("status", "worker_status", {"worker_id": "abcd1234"}, True),
    )
    row = json.loads(stream.getvalue())
    assert row["type"] == "worker_status_result"
    assert row["detail"]["worker_id"] == "abcd1234"
    assert row["detail"]["state"] == "working"
    assert row["detail"]["lifecycle"] == "ready"
    assert row["detail"]["activity"]["tool_in_flight"] == "Read"
    assert row["detail"]["activity"]["files"] == ["a.py"]
    assert "private failure text" not in stream.getvalue()


async def test_a_started_worker_is_traced_by_id_without_its_task() -> None:
    call, workers, stream = _receipt_call()
    await call._runner.answer(
        AsyncMock(spec=Conversation),
        ClientToolCall(
            "start",
            "start_worker",
            {"task": "private task words", "project": "/repo"},
            True,
        ),
    )
    row = json.loads(stream.getvalue())
    assert row["type"] == "worker_started"
    assert row["detail"] == {
        "tool_call_id": "start",
        "worker_id": workers.known[-1]["id"],
    }
    assert "private task words" not in stream.getvalue()


class _BrokenTrace(io.StringIO):
    """A trace file that cannot be written, as a full disk would be."""

    def write(self, text: str, /) -> int:
        raise OSError("disk full")


async def test_a_trace_that_cannot_be_written_still_answers_the_tool() -> None:
    call, _, _ = _receipt_call(_BrokenTrace())
    conv = AsyncMock(spec=Conversation)
    await call._runner.answer(
        conv,
        ClientToolCall("status", "worker_status", {"worker_id": "abcd1234"}, True),
    )
    conv.send_tool_result.assert_awaited_once()
    assert conv.send_tool_result.await_args.args[0] == "status"
    assert call.status()["state"] == "connecting"


async def test_the_tool_result_is_sent_before_the_trace_is_written() -> None:
    order: list[str] = []
    stream = io.StringIO()
    call, _, _ = _receipt_call(stream)
    conv = AsyncMock(spec=Conversation)

    async def sent(*_: object, **__: object) -> None:
        order.append(f"sent:{bool(stream.getvalue())}")

    conv.send_tool_result.side_effect = sent
    await call._runner.answer(
        conv,
        ClientToolCall("status", "worker_status", {"worker_id": "abcd1234"}, True),
    )
    assert order == ["sent:False"]
    assert stream.getvalue()


async def test_a_trace_failure_is_logged_by_type_and_tool_without_its_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    call, _, _ = _receipt_call(_BrokenTrace())
    with caplog.at_level(logging.INFO):
        await call._runner.answer(
            AsyncMock(spec=Conversation),
            ClientToolCall("status", "worker_status", {"worker_id": "abcd1234"}, True),
        )
    assert "worker_status" in caplog.text
    assert "OSError" in caplog.text
    assert "disk full" not in caplog.text


async def test_the_status_keeps_every_tool_call_the_call_made() -> None:
    call = _call(_Peer([]))
    conv = AsyncMock(spec=Conversation)
    for n in range(25):
        await call._runner.answer(
            conv, ClientToolCall(f"t{n}", "list_workers", {}, expects_response=False)
        )
    shown = cast("list[dict[str, object]]", call.status()["tool_calls"])
    assert len(shown) == 25


class _ScriptedSpeaker:
    """A speaker whose finish() returns text, raises, or blocks like a reply playing."""

    def __init__(
        self,
        result: str | None = None,
        error: BaseException | None = None,
        *,
        blocks: bool = False,
        pause_s: float = 0.0,
    ) -> None:
        self.notes: tuple[str, ...] = ()
        self.started = asyncio.Event()
        self._result, self._error, self._blocks = result, error, blocks
        self._pause_s = pause_s

    async def play(self, audio: Audio) -> None:
        del audio

    def note_tool_call(self) -> None:
        pass

    async def interrupt(self, event_id: int) -> None:
        del event_id

    async def close(self) -> None:
        pass

    async def finish(self) -> str | None:
        self.started.set()
        if self._blocks:
            await asyncio.sleep(10)
        await asyncio.sleep(self._pause_s)
        if self._error is not None:
            raise self._error
        return self._result


class _HangingPeer(_Peer):
    async def receive(self) -> object:
        await asyncio.sleep(10)
        raise EOFError


async def _group_dial(*errors: Exception) -> tuple[str, SessionOptions]:
    raise ExceptionGroup("tasks", list(errors))


@dataclass(frozen=True)
class _Ending:
    """One way a call ends, and the final status every client must read."""

    peer: _Peer
    speaker: _ScriptedSpeaker | AgentSpeaker
    state: Literal["ended", "failed"]
    ended_by: str | None
    error: str | None = None  # Text the failure must contain; None: no error.
    note: str | None = None  # Text a status note must contain.
    faults: tuple[Exception, ...] = ()  # Raised together from the dial.
    cancel: Literal["", "live", "play_out"] = ""  # call_stop at that moment.


def _reply_peer() -> _Peer:
    return _Peer([Audio(b"\x01\x00" * 8, 1)])


_ENDINGS = {
    "caller hang-up": _Ending(
        _HangingPeer([]), _ScriptedSpeaker(), "ended", "caller", cancel="live"
    ),
    "remote hang-up, clean finish": _Ending(
        _Peer([]), _ScriptedSpeaker(), "ended", "peer"
    ),
    "remote hang-up, finish returns text": _Ending(
        _Peer([]), _ScriptedSpeaker("device gone"), "failed", None, error="device gone"
    ),
    "finish raises an ordinary error": _Ending(
        _Peer([]),
        _ScriptedSpeaker(error=RuntimeError("release failed")),
        "failed",
        None,
        error="release failed",
    ),
    "finish raises a device stop": _Ending(
        _Peer([]),
        _ScriptedSpeaker(error=OutputDeviceLostError("device stopped")),
        "failed",
        None,
        error="device stopped",
    ),
    "call_stop during play-out": _Ending(
        _Peer([]), _ScriptedSpeaker(blocks=True), "ended", "peer", cancel="play_out"
    ),
    "agent end_call close, clean": _Ending(
        _Peer([_END_CALL]), _ScriptedSpeaker(), "ended", "agent"
    ),
    "agent end_call close, call_stop during play-out": _Ending(
        _Peer([_END_CALL]),
        _ScriptedSpeaker(blocks=True),
        "ended",
        "agent",
        cancel="play_out",
    ),
    "EOFError with a ConvAIError": _Ending(
        _Peer([]),
        _ScriptedSpeaker(),
        "failed",
        None,
        error="send failed",
        faults=(EOFError(), ConvAIError("send failed")),
    ),
    "EOFError with an ordinary error": _Ending(
        _Peer([]),
        _ScriptedSpeaker(),
        "failed",
        None,
        error="connection reset",
        faults=(EOFError(), OSError("connection reset")),
    ),
    "late device confirmation": _Ending(
        _reply_peer(),
        AgentSpeaker(cast("PlaybackQueue", LatePlayback())),
        "ended",
        "peer",
        note="did not confirm",
    ),
    "already failed, then finish returns text": _Ending(
        _Peer([]),
        _ScriptedSpeaker("device gone"),
        "failed",
        None,
        error="connection reset",
        note="device gone",
        faults=(EOFError(), OSError("connection reset")),
    ),
}


@pytest.mark.parametrize("ending", _ENDINGS.values(), ids=list(_ENDINGS))
async def test_every_way_a_call_ends_settles_it_once(ending: _Ending) -> None:
    """Once run() and the launcher return, the call is final and consistent."""
    call = _call(ending.peer, speaker=cast("AgentSpeaker", ending.speaker))
    states: list[str] = []
    live_ended_by: list[object] = []  # ended_by read while the call is non-final

    async def launched() -> None:
        try:  # What the launcher does around call.run.
            await call.run(
                (lambda: _group_dial(*ending.faults)) if ending.faults else _dial
            )
        except (OSError, RuntimeError, ValueError) as exc:
            call.mark_failed(str(exc) or type(exc).__name__)

    async def poll() -> None:
        while True:
            status = call.status()
            states.append(cast("str", status["state"]))
            if status["state"] in {"connecting", "live"}:
                live_ended_by.append(status["ended_by"])
            await asyncio.sleep(0.001)

    task, poller = asyncio.create_task(launched()), asyncio.create_task(poll())
    async with asyncio.timeout(10):
        if ending.cancel == "live":
            while call.status()["state"] != "live":
                await asyncio.sleep(0.001)
            task.cancel()
        elif ending.cancel == "play_out":
            await cast("_ScriptedSpeaker", ending.speaker).started.wait()
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    poller.cancel()
    status = call.status()
    assert status["state"] == ending.state
    assert status["ended_by"] == ending.ended_by
    if ending.state == "failed":
        assert ending.error is not None
        assert ending.error in str(status["error"])
    else:
        assert status["error"] is None
    notes = cast("list[str]", status["notes"])
    assert (ending.note is None) or any(ending.note in n for n in notes)
    assert not ("ended" in states and "failed" in states[states.index("ended") :])
    assert set(live_ended_by) <= {None, "agent"}  # a hang-up is nobody's until final


async def test_a_remote_hang_up_is_nobodys_until_the_reply_has_played_out() -> None:
    """docs/voice-call.tex: live implies ended_by is nobody or the agent."""
    call = _call(_Peer([]), speaker=cast("AgentSpeaker", _ScriptedSpeaker(pause_s=0.1)))
    task = asyncio.create_task(call.run(_dial))
    live: list[object] = []
    async with asyncio.timeout(10):
        while not task.done():
            status = call.status()
            if status["state"] == "live":
                live.append(status["ended_by"])
            await asyncio.sleep(0.001)
    assert live
    assert set(live) == {None}
    assert call.status()["state"] == "ended"
    assert call.status()["ended_by"] == "peer"
    assert str(call.outcome()) == "ended by peer, 0 tool calls"


async def test_the_handoff_of_a_call_that_has_not_ended_cannot_be_sealed() -> None:
    call = _call(_Peer([]))
    with pytest.raises(ValueError, match="the call has not ended"):
        call.seal_handoff()


_QUESTION = "Which worker would you like me to start on that?"


class _EchoPeer(_Peer):
    """A peer that records what it is sent as text, or has already closed."""

    def __init__(self, events: list[object], *, closed: bool = False) -> None:
        super().__init__(events)
        self.texts: list[str] = []
        self.audio: list[bytes] = []
        self.sent_at_notice = -1
        self._closed = closed

    async def send_text(self, text: str) -> None:
        if self._closed:
            raise EOFError
        self.texts.append(text)
        self.sent_at_notice = len(self.audio)

    async def send_audio(self, pcm: bytes) -> None:
        self.audio.append(pcm)


async def test_audio_of_a_cut_reply_is_not_the_agent_speaking() -> None:
    """The mute deadline moves only for audio the speaker accepted.

    The reply was cut by a barge-in; its late audio is dropped, so a loop found
    afterwards must not leave the caller muted over audio that never plays.
    """
    peer = _EchoPeer(
        [
            AgentResponse(_QUESTION, 7, "r7"),
            Audio(bytes(640), 7),
            Interruption(7),
            *[UserTranscript(_QUESTION, None)] * 3,
            Audio(bytes(32_000), 7),
        ]
    )
    call = _call(peer)
    await call.run(_dial)
    assert len(peer.texts) == 1
    assert not call._heard.is_muted()


async def test_a_flush_ends_the_agent_speaking() -> None:
    """A barge-in flushes the queued audio, so the agent is silent from then on."""
    peer = _EchoPeer(
        [
            AgentResponse(_QUESTION, 7, "r7"),
            Audio(bytes(32_000), 7),
            Interruption(7),
            *[UserTranscript(_QUESTION, None)] * 3,
        ]
    )
    call = _call(peer)
    await call.run(_dial)
    assert len(peer.texts) == 1
    assert not call._heard.is_muted()


async def test_a_refused_echo_notice_keeps_the_agents_hangup() -> None:
    """The agent's end_call is already queued behind the echoes; it still counts."""
    peer = _EchoPeer(
        [
            AgentResponse(_QUESTION, 1, "r1"),
            Audio(bytes(640), 1),
            *[UserTranscript(_QUESTION, None)] * 3,
            _END_CALL,
        ],
        closed=True,
    )
    call = _call(peer)
    await call.run(_dial)
    status = call.status()
    assert status["state"] == "ended"
    assert status["ended_by"] == "agent"


async def test_a_scripted_call_has_no_echo_matching_and_no_muting() -> None:
    """A script's audio never carries the agent's voice, so no turn is dropped."""
    peer = _EchoPeer(
        [
            AgentResponse(_QUESTION, 1, "r1"),
            Audio(bytes(32_000), 1),
            *[UserTranscript(_QUESTION, None)] * 3,
        ]
    )
    call = _call(peer, audio=_Scripted())
    await call.run(_dial)
    turns = cast("list[dict[str, str]]", call.status()["transcript"])
    users = [turn for turn in turns if turn["role"] == "user"]
    assert len(users) == 3
    assert peer.texts == []
    assert not call._heard.is_muted()


async def test_a_dropped_echo_is_traced_by_counts_and_score_never_words() -> None:
    peer = _EchoPeer(
        [
            AgentResponse(_QUESTION, 1, "r1"),
            Audio(bytes(640), 1),
            UserTranscript("Which worker would you-", 2),
        ]
    )
    trace = MagicMock(spec=EventTrace)
    call = _call(peer, trace=trace)
    await call.run(_dial)
    trace.record.assert_any_call(
        "note",
        "echo_transcript",
        {"heard_words": 4, "said_words": 10, "score": 1.0, "age_s": ANY},
    )


class _OpenMic:
    """Caller audio from a microphone that never stops."""

    is_microphone = True

    def open(self) -> None:
        pass

    async def chunks(self) -> AsyncIterator[bytes]:
        while True:
            await asyncio.sleep(0)
            yield bytes(640)

    def close(self) -> None:
        pass


async def test_the_caller_is_not_forwarded_once_the_loop_is_found() -> None:
    """After the third echo, no microphone audio reaches the agent while it speaks."""
    peer = _EchoPeer(
        [
            AgentResponse(_QUESTION, 1, "r1"),
            Audio(bytes(32_000), 1),
            *[UserTranscript(_QUESTION, None)] * 3,
            *[UserTranscript(_QUESTION, None)] * 3,
        ]
    )
    call = _call(peer, audio=_OpenMic())
    await call.run(_dial)
    assert len(peer.texts) == 1
    assert peer.sent_at_notice > 0  # the microphone was forwarded before the loop
    assert len(peer.audio) == peer.sent_at_notice


def _noted(trace: MagicMock, note: str) -> list[object]:
    """Return the data of each trace note named *note*."""
    return [c.args[2] for c in trace.record.call_args_list if c.args[1] == note]


async def test_a_found_echo_loop_is_traced() -> None:
    peer = _EchoPeer(
        [
            AgentResponse(_QUESTION, 1, "r1"),
            Audio(bytes(640), 1),
            *[UserTranscript(_QUESTION, None)] * 3,
        ]
    )
    trace = MagicMock(spec=EventTrace)
    await _call(peer, trace=trace).run(_dial)
    assert _noted(trace, "echo_loop_found") == [{"echoes": 3}]


async def test_an_absorbed_interruption_is_traced_with_its_reason() -> None:
    peer = _EchoPeer(
        [
            AgentResponse(_QUESTION, 1, "r1"),
            Audio(bytes(640), 1),
            UserTranscript("Which worker would you-", 2),
            Interruption(1),
        ]
    )
    trace = MagicMock(spec=EventTrace)
    await _call(peer, trace=trace).run(_dial)
    assert _noted(trace, "interruption_absorbed") == [{"reason": "paired"}]


async def test_muted_caller_audio_is_counted_in_the_trace_never_heard() -> None:
    peer = _EchoPeer(
        [
            AgentResponse(_QUESTION, 1, "r1"),
            Audio(bytes(32_000), 1),
            *[UserTranscript(_QUESTION, None)] * 3,
            *[UserTranscript(_QUESTION, None)] * 3,
        ]
    )
    trace = MagicMock(spec=EventTrace)
    await _call(peer, audio=_OpenMic(), trace=trace).run(_dial)
    counts = cast("list[dict[str, int]]", _noted(trace, "caller_audio_muted"))
    assert counts
    assert all(note["chunks"] > 0 for note in counts)


class _LoudMic(_OpenMic):
    """Caller audio from a microphone whose owner never stops talking."""

    async def chunks(self) -> AsyncIterator[bytes]:
        while True:
            await asyncio.sleep(0)
            yield array("h", [8000] * 320).tobytes()


async def test_a_caller_who_talks_over_the_loop_mute_is_forwarded() -> None:
    """A real request during the mute must reach the agent, not wait on a transcript."""
    peer = _EchoPeer(
        [
            AgentResponse(_QUESTION, 1, "r1"),
            Audio(bytes(32_000), 1),
            *[UserTranscript(_QUESTION, None)] * 3,
            *[Audio(bytes(640), 1)] * 5,  # the agent talks on; no transcript yet
        ]
    )
    call = _call(peer, audio=_LoudMic())
    await call.run(_dial)
    assert len(peer.audio) > peer.sent_at_notice
