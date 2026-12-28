"""Tests for :mod:`punt_vox.daemon.voice_call.launcher`.

The launcher assembles one call from a ``call_start`` request. These tests
drive :meth:`CallLauncher.launch` with a peer that hangs up at once, a fake
``sounddevice`` for the microphone path, and a connector double in place of
the ElevenLabs account, and read what the launcher built: the input it chose,
the trace it reserved, the log lines it emitted, and the call it returned.
"""

from __future__ import annotations

import asyncio
import gc
import json
import logging
import sys
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, cast
from uuid import uuid4

import pytest
from conversation_mode._mic_fakes import (
    FakeBackend,
    FakeInputStream,
    FakePortAudioError,
    fake_sounddevice,
)

from punt_vox.daemon.voice_agent.events import AgentToolResponse, Metadata
from punt_vox.daemon.voice_agent.fault import ConvAIError
from punt_vox.daemon.voice_agent.session import Conversation
from punt_vox.daemon.voice_call.agent_operations import AgentOperations
from punt_vox.daemon.voice_call.call_services import CallServices
from punt_vox.daemon.voice_call.call_trace import CallTrace
from punt_vox.daemon.voice_call.handoff import Handoff
from punt_vox.daemon.voice_call.inputs import ScriptInput
from punt_vox.daemon.voice_call.launcher import CallLauncher
from punt_vox.daemon.voice_call.progress import ProgressEvents
from punt_vox.daemon.voice_call.return_brief import ReturnBrief

from .fakes import FakePlayback, FakeSessions, FakeWorkers, snapshot

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable
    from contextlib import AbstractContextManager
    from uuid import UUID

    from sounddevice import DeviceInfo

    from punt_vox.daemon.playback import PlaybackQueue
    from punt_vox.daemon.voice_agent.contracts import SessionOptions
    from punt_vox.daemon.voice_agent.trace import EventTrace
    from punt_vox.daemon.voice_call.agent_link import Opener
    from punt_vox.daemon.voice_call.call_outcome import CallOutcome
    from punt_vox.daemon.voice_call.contracts import ProjectAllowlist

_LOG = "punt_vox.daemon.voice_call.call_log"


class _Connector:
    """An account that signs one URL and records every teardown."""

    def __init__(self) -> None:
        self.connections: list[tuple[str, ...]] = []
        self.teardowns = 0
        self.retirements = 0

    def retire_stale(self) -> None:
        self.retirements += 1

    def connection(self, tools: object) -> tuple[str, tuple[str, ...]]:
        self.connections.append(
            tuple(str(tool) for tool in cast("tuple[object, ...]", tools))
        )
        return "ws://peer", ("tool_a",)

    def teardown(self) -> None:
        self.teardowns += 1


class _HangUp:
    """A conversation whose peer hangs up as soon as it is answered."""

    def __init__(self) -> None:
        self.metadata = Metadata("conv_launch", "pcm_16000", "pcm_16000")
        self.sent: list[bytes] = []

    async def receive(self) -> object:
        await asyncio.sleep(0.01)
        raise EOFError

    async def send_audio(self, pcm: bytes) -> None:
        self.sent.append(pcm)

    async def send_tool_result(
        self, tool_call_id: str, result: str, *, is_error: bool
    ) -> None:
        del tool_call_id, result, is_error


class _Opener:
    """Record each dial and hand the call a :class:`_HangUp` peer."""

    def __init__(self) -> None:
        self.dials: list[tuple[str, SessionOptions]] = []
        self.peers: list[_HangUp] = []
        self.traces: list[EventTrace] = []

    @asynccontextmanager
    async def __call__(
        self, url: str, options: SessionOptions, *, trace: EventTrace
    ) -> AsyncGenerator[_HangUp]:
        self.traces.append(trace)
        self.dials.append((url, options))
        peer = _HangUp()
        self.peers.append(peer)
        yield peer


class _HoldMusic:
    """Count how many times the hold-music context was entered and left."""

    def __init__(self) -> None:
        self.entered = 0
        self.left = 0

    def __call__(self) -> AbstractContextManager[None]:
        return self

    def __enter__(self) -> None:
        self.entered += 1

    def __exit__(self, *exc_info: object) -> None:
        self.left += 1


_FRESH_TAIL = ", context fresh:no-session-id, session -"


def _launcher(
    trace_dir: Path,
    *,
    connector: _Connector | None = None,  # None: an account with no key.
    opener: _Opener | None = None,  # None: the real conversation opener.
    hold_music: Callable[[], AbstractContextManager[None]] = nullcontext,
    sessions: FakeSessions | None = None,
) -> CallLauncher:
    workers = FakeWorkers()
    services = CallServices(
        workers,
        cast("ProjectAllowlist", workers),
        cast("PlaybackQueue", FakePlayback()),
        sessions or FakeSessions(),
    )
    return CallLauncher(
        services,
        AgentOperations(connector),
        CallLauncher.Setup(
            trace_dir,
            cast("Opener", opener) if opener is not None else Conversation.open,
            ProgressEvents(),
        ),
        hold_music=hold_music,
    )


def _script(tmp_path: Path) -> list[dict[str, object]]:
    pcm = tmp_path / "turn.pcm"
    pcm.write_bytes(b"\x05\x00" * 320)
    return [{"pcm_path": str(pcm), "pause_s": 0.0}]


class TestEchoGuard:
    @pytest.mark.parametrize(
        "declaration", [{}, {"echo_control": True}, {"echo_control": "speakers"}]
    )
    async def test_a_mic_call_without_echo_protection_is_refused_before_any_work(
        self, tmp_path: Path, declaration: dict[str, object]
    ) -> None:
        connector = _Connector()
        launcher = _launcher(tmp_path, connector=connector)
        with pytest.raises(ValueError, match="Live calls require echo protection"):
            await launcher.launch(uuid4(), {"type": "call_start", **declaration})
        assert connector.connections == []
        assert list(tmp_path.iterdir()) == []

    async def test_the_refusal_names_both_remedies(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError) as failure:
            await _launcher(tmp_path).launch(uuid4(), {"type": "call_start"})
        assert "vox call --headset" in str(failure.value)
        assert "vox call --aec" in str(failure.value)

    async def test_a_script_call_needs_no_echo_declaration(
        self, tmp_path: Path
    ) -> None:
        opener = _Opener()
        launcher = _launcher(tmp_path, connector=_Connector(), opener=opener)
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        await active.wait_connected(5)
        await active.cancel()
        assert len(opener.dials) == 1


class TestInputSelection:
    async def test_a_script_request_feeds_the_script_to_the_peer(
        self, tmp_path: Path
    ) -> None:
        opener = _Opener()
        launcher = _launcher(tmp_path, connector=_Connector(), opener=opener)
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        await active.wait_connected(5)
        await asyncio.sleep(0.05)
        await active.cancel()
        (peer,) = opener.peers
        assert peer.sent
        assert peer.sent[0].startswith(b"\x05\x00" * 320)

    async def test_old_agents_are_retired_in_the_background_once_connected(
        self, tmp_path: Path
    ) -> None:
        connector = _Connector()
        launcher = _launcher(tmp_path, connector=connector, opener=_Opener())
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        await active.wait_connected(5)
        await asyncio.sleep(0.05)
        await active.cancel()
        assert connector.retirements == 1

    async def test_a_malformed_script_is_refused_before_any_work(
        self, tmp_path: Path
    ) -> None:
        connector = _Connector()
        launcher = _launcher(tmp_path, connector=connector)
        with pytest.raises(ValueError, match="script must be a list"):
            await launcher.launch(uuid4(), {"type": "call_start", "script": "x"})
        assert connector.connections == []
        assert list(tmp_path.iterdir()) == []

    @pytest.mark.parametrize("echo_control", ["headset", "aec"])
    async def test_a_mic_request_captures_through_portaudio(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, echo_control: str
    ) -> None:
        backend = fake_sounddevice(monkeypatch)
        opener = _Opener()
        launcher = _launcher(tmp_path, connector=_Connector(), opener=opener)
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "echo_control": echo_control}
        )
        await active.wait_connected(5)
        await asyncio.sleep(0.05)
        await active.cancel()
        (stream,) = backend.created
        assert stream.kwargs["samplerate"] == 16_000
        assert stream.closed


class TestTraceAndLog:
    async def test_the_trace_is_reserved_under_the_call_id(
        self, tmp_path: Path
    ) -> None:
        call_id = uuid4()
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        active = await launcher.launch(
            call_id, {"type": "call_start", "script": _script(tmp_path)}
        )
        await active.cancel()
        trace = tmp_path / f"call-{call_id.hex}.jsonl"
        assert active.status()["trace"] == str(trace)
        assert trace.exists()
        assert (trace.stat().st_mode & 0o777) == 0o600

    async def test_a_reused_call_id_is_refused(self, tmp_path: Path) -> None:
        call_id = uuid4()
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        request: dict[str, object] = {
            "type": "call_start",
            "script": _script(tmp_path),
        }
        active = await launcher.launch(call_id, request)
        await active.cancel()
        with pytest.raises(ValueError, match="call_id has already been used"):
            await launcher.launch(call_id, request)

    async def test_a_missing_trace_dir_is_created_privately(
        self, tmp_path: Path
    ) -> None:
        trace_dir = tmp_path / "a" / "b"
        launcher = _launcher(trace_dir, connector=_Connector(), opener=_Opener())
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        await active.cancel()
        assert (trace_dir.stat().st_mode & 0o777) == 0o700

    async def test_the_lifecycle_is_logged_start_to_end(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.INFO, logger=_LOG)
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        await active.wait_connected(5)
        while active.running:
            await asyncio.sleep(0.01)
        messages = [r.message for r in caplog.records if r.name == _LOG]
        assert (
            messages[0]
            == "Call starting: input script, echo control none" + _FRESH_TAIL
        )
        assert messages[1] == "Call live: conversation conv_launch"
        assert messages[2].startswith(
            "Call ended: ended by peer, 0 tool calls, duration "
        )
        assert messages[2].endswith(f", trace {active.status()['trace']}")

    async def test_a_cancelled_call_still_logs_its_end(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.INFO, logger=_LOG)
        connector = _Connector()
        launcher = _launcher(tmp_path, connector=connector, opener=_Opener())
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        await asyncio.sleep(0)  # the task enters the log context
        await active.cancel()
        (ended,) = [
            r.message for r in caplog.records if r.message.startswith("Call ended:")
        ]
        assert ended.startswith("Call ended: ended by caller, 0 tool calls")

    async def test_the_departure_brief_is_saved_beside_the_trace(
        self, tmp_path: Path
    ) -> None:
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        await active.wait_connected(5)
        while active.running:
            await asyncio.sleep(0.01)
        assert json.loads((tmp_path / "departure.json").read_text()) == {}


class TestTaskLifecycle:
    async def test_hold_music_wraps_the_whole_call(self, tmp_path: Path) -> None:
        music = _HoldMusic()
        launcher = _launcher(
            tmp_path, connector=_Connector(), opener=_Opener(), hold_music=music
        )
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        await asyncio.sleep(0)  # the task enters the hold-music context
        assert music.entered == 1
        assert music.left == 0
        await active.cancel()
        assert music.left == 1

    async def test_the_dial_registers_the_boss_tools(self, tmp_path: Path) -> None:
        connector = _Connector()
        opener = _Opener()
        launcher = _launcher(tmp_path, connector=connector, opener=opener)
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        await active.wait_connected(5)
        await active.cancel()
        (tools,) = connector.connections
        assert any("start_worker" in tool for tool in tools)
        ((url, options),) = opener.dials
        assert url == "ws://peer"
        assert options.tool_ids == ("tool_a",)

    async def test_the_trace_stream_is_closed_when_the_task_ends(
        self, tmp_path: Path
    ) -> None:
        opener = _Opener()
        launcher = _launcher(tmp_path, connector=_Connector(), opener=opener)
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        await active.wait_connected(5)
        (trace,) = opener.traces
        trace.record("in", "ping", {"event_id": 1})
        while active.running:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0)  # the done callback closes the stream
        path = Path(str(active.status()["trace"]))
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        assert [row["type"] for row in rows] == ["ping", "call_end"]
        with pytest.raises(ValueError, match="closed file"):
            trace.record("in", "ping", {"event_id": 2})

    async def test_an_unprovisioned_account_fails_the_launch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
        launcher = _launcher(tmp_path, opener=_Opener())
        with pytest.raises(ValueError, match="ELEVENLABS_API_KEY"):
            await launcher.launch(
                uuid4(), {"type": "call_start", "script": _script(tmp_path)}
            )
        assert list(tmp_path.iterdir()) == [tmp_path / "turn.pcm"]

    async def test_teardown_deletes_the_agent_registration(
        self, tmp_path: Path
    ) -> None:
        connector = _Connector()
        launcher = _launcher(tmp_path, connector=connector)
        await launcher.teardown()
        assert connector.teardowns == 1


class TestSetupFailure:
    """A failure between the starting line and the task leaves one end line."""

    @staticmethod
    def _lines(caplog: pytest.LogCaptureFixture) -> list[str]:
        return [r.message for r in caplog.records if r.name == _LOG]

    async def test_a_provisioning_failure_logs_not_started_once(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        caplog.set_level(logging.INFO, logger=_LOG)

        async def fail(_operations: AgentOperations) -> None:
            raise ConvAIError("agent provisioning failed")

        monkeypatch.setattr(AgentOperations, "prepare", fail)
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        with pytest.raises(ConvAIError, match="agent provisioning failed"):
            await launcher.launch(
                uuid4(), {"type": "call_start", "script": _script(tmp_path)}
            )
        assert self._lines(caplog) == [
            "Call starting: input script, echo control none" + _FRESH_TAIL,
            "Call not started: ConvAIError",
        ]

    async def test_a_reused_call_id_logs_not_started_without_a_second_end(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.INFO, logger=_LOG)
        call_id = uuid4()
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        request: dict[str, object] = {
            "type": "call_start",
            "script": _script(tmp_path),
        }
        active = await launcher.launch(call_id, request)
        await asyncio.sleep(0)  # the task enters the log context
        await active.cancel()
        with pytest.raises(ValueError, match="call_id has already been used"):
            await launcher.launch(call_id, request)
        lines = self._lines(caplog)
        assert sum(line.startswith("Call ended:") for line in lines) == 1
        assert lines[-2:] == [
            "Call starting: input script, echo control none" + _FRESH_TAIL,
            "Call not started: ValueError",
        ]

    async def test_an_unusable_trace_dir_logs_the_error_type_without_its_path(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.INFO, logger=_LOG)
        trace_dir = tmp_path / "traces"
        trace_dir.write_text("not a directory")
        launcher = _launcher(trace_dir, connector=_Connector(), opener=_Opener())
        with pytest.raises(OSError, match="traces"):
            await launcher.launch(
                uuid4(), {"type": "call_start", "script": _script(tmp_path)}
            )
        assert self._lines(caplog)[-1] == "Call not started: FileExistsError"
        assert not any(str(tmp_path) in line for line in self._lines(caplog))


class TestTaskFailure:
    """An exception in the task outside call.run still reaches the caller."""

    class _BrokenMusic:
        def __call__(self) -> AbstractContextManager[None]:
            return self

        def __enter__(self) -> None:
            raise RuntimeError("hold music player is not installed at /opt/x")

        def __exit__(self, *exc_info: object) -> None:
            pass

    async def test_hold_music_failing_on_entry_fails_the_call_promptly(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.INFO, logger=_LOG)
        launcher = _launcher(
            tmp_path,
            connector=_Connector(),
            opener=_Opener(),
            hold_music=self._BrokenMusic(),
        )
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        async with asyncio.timeout(20):
            await active.wait_connected(30)
        status = active.status()
        assert status["state"] == "failed"
        assert status["error"] == (
            "RuntimeError: hold music player is not installed at <path>"
        )
        (ended,) = [
            r.message for r in caplog.records if r.message.startswith("Call ended:")
        ]
        assert "error RuntimeError: hold music player is not installed at <path>" in (
            ended
        )

    async def test_the_exception_the_task_ended_with_is_logged_once(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The done callback logs it; a later cancel does not log it again."""
        caplog.set_level(logging.WARNING, logger="punt_vox.daemon.voice_call")
        launcher = _launcher(
            tmp_path,
            connector=_Connector(),
            opener=_Opener(),
            hold_music=self._BrokenMusic(),
        )
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        await asyncio.sleep(0.05)
        await active.cancel()
        lines = [
            (r.name, r.message)
            for r in caplog.records
            if r.message.startswith("Call task ended with")
        ]
        ended = (
            "Call task ended with RuntimeError: hold music player is not installed "
            "at <path>"
        )
        assert lines == [("punt_vox.daemon.voice_call.call_task", ended)]

    async def test_a_failed_task_nobody_awaits_never_reports_an_unretrieved_exception(
        self, tmp_path: Path
    ) -> None:
        """wait_connected returns the failed status; the task is then dropped.

        asyncio reports "Task exception was never retrieved" through the
        loop's exception handler when such a task is collected, so the done
        callback must have read the exception already.
        """
        reported: list[dict[str, object]] = []
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _loop, context: reported.append(context))
        launcher = _launcher(
            tmp_path,
            connector=_Connector(),
            opener=_Opener(),
            hold_music=self._BrokenMusic(),
        )
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        async with asyncio.timeout(20):
            await active.wait_connected(30)
        assert active.status()["state"] == "failed"
        assert not active.running
        del active
        gc.collect()
        await asyncio.sleep(0)
        assert reported == []


class TestMicrophoneBeforeDial:
    """The microphone is opened before the agent is dialled, never after."""

    async def test_a_microphone_that_cannot_open_refuses_the_call_without_a_dial(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.INFO, logger=_LOG)

        def refuse(**_kwargs: object) -> FakeInputStream:
            raise FakePortAudioError("Error opening RawInputStream: Device unavailable")

        fake_sounddevice(monkeypatch, FakeBackend(open_stream=refuse))
        connector = _Connector()
        launcher = _launcher(tmp_path, connector=connector, opener=_Opener())
        with pytest.raises(OSError, match="cannot open input device Fake Microphone"):
            await launcher.launch(
                uuid4(), {"type": "call_start", "echo_control": "headset"}
            )
        assert connector.connections == []
        assert not (tmp_path / "departure.json").exists()
        lines = [r.message for r in caplog.records if r.name == _LOG]
        assert lines[-1] == "Call not started: OSError"

    async def test_a_refused_microphone_gives_the_call_id_back(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The trace reserved for a call that never dialled is released.

        A retry with the same explicit call ID, once the microphone is free,
        must reach the connector instead of being refused as already used.
        """
        attempts: list[int] = []

        def refuse_once(**kwargs: object) -> FakeInputStream:
            attempts.append(1)
            if len(attempts) == 1:
                raise FakePortAudioError("Error opening RawInputStream: Device busy")
            return FakeInputStream(**kwargs)

        fake_sounddevice(monkeypatch, FakeBackend(open_stream=refuse_once))
        connector = _Connector()
        launcher = _launcher(tmp_path, connector=connector, opener=_Opener())
        call_id = uuid4()
        request: dict[str, object] = {"type": "call_start", "echo_control": "headset"}
        with pytest.raises(OSError, match="cannot open input device"):
            await launcher.launch(call_id, request)
        assert list(tmp_path.iterdir()) == []  # the reservation was undone
        active = await launcher.launch(call_id, request)
        await active.wait_connected(5)
        await active.cancel()
        assert len(connector.connections) == 1
        assert active.status()["trace"] == str(tmp_path / f"call-{call_id.hex}.jsonl")

    async def test_a_microphone_that_cannot_start_gives_the_call_id_back(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A stream that opens but will not start is a refused microphone too.

        sounddevice raises PortAudioError from start, not OSError; the
        adapter converts it, so the launcher releases the trace the same way
        and a retry with the same call ID reaches the connector.
        """
        attempts: list[FakeInputStream] = []

        def start_fails_once(**kwargs: object) -> FakeInputStream:
            if attempts:
                stream = FakeInputStream(**kwargs)
            else:
                error = FakePortAudioError("Error starting stream: Device unavailable")
                stream = FakeInputStream.unstartable(error, **kwargs)
            attempts.append(stream)
            return stream

        fake_sounddevice(monkeypatch, FakeBackend(open_stream=start_fails_once))
        connector = _Connector()
        launcher = _launcher(tmp_path, connector=connector, opener=_Opener())
        call_id = uuid4()
        request: dict[str, object] = {"type": "call_start", "echo_control": "headset"}
        with pytest.raises(OSError, match="cannot open input device Fake Microphone"):
            await launcher.launch(call_id, request)
        assert attempts[0].closed
        assert list(tmp_path.iterdir()) == []  # the reservation was undone
        active = await launcher.launch(call_id, request)
        await active.wait_connected(5)
        await active.cancel()
        assert len(connector.connections) == 1
        assert active.status()["trace"] == str(tmp_path / f"call-{call_id.hex}.jsonl")

    async def test_a_device_table_that_cannot_be_re_read_gives_the_call_id_back(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A refresh PortAudio refuses is a refused microphone too.

        sounddevice raises PortAudioError from the re-read, which the
        launcher does not release the trace on; the backend converts it to
        the OSError it does, so a retry with the same call ID reaches the
        connector once the library initializes again.
        """
        fake_sounddevice(monkeypatch)
        sounddevice = sys.modules["sounddevice"]
        failures = [FakePortAudioError("Error initializing: Host API not found")]

        def initialize() -> None:
            if failures:
                raise failures.pop()

        monkeypatch.setattr(sounddevice, "_initialize", initialize)
        connector = _Connector()
        launcher = _launcher(tmp_path, connector=connector, opener=_Opener())
        call_id = uuid4()
        request: dict[str, object] = {"type": "call_start", "echo_control": "headset"}
        with pytest.raises(OSError, match="cannot re-read the audio device table"):
            await launcher.launch(call_id, request)
        assert list(tmp_path.iterdir()) == []  # the reservation was undone
        active = await launcher.launch(call_id, request)
        await active.wait_connected(5)
        await active.cancel()
        assert len(connector.connections) == 1
        assert active.status()["trace"] == str(tmp_path / f"call-{call_id.hex}.jsonl")

    async def test_a_device_reported_without_a_rate_gives_the_call_id_back(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A device PortAudio reports with no sample rate is a refused microphone.

        The device's validation raises ValueError, which the launcher does not
        release the trace on; the backend converts it to the OSError the
        launcher does, so a retry with the same call ID reaches the connector.
        """
        backend = fake_sounddevice(monkeypatch)
        sounddevice = sys.modules["sounddevice"]
        rate_missing = True  # The first launch sees a device with no rate.

        def query_devices(kind: str | None = None) -> DeviceInfo | list[DeviceInfo]:
            rate = 0.0 if rate_missing else backend.device().default_samplerate_hz
            info: DeviceInfo = {
                "name": backend.device().name,
                "default_samplerate": rate,
            }
            return [info] if kind is None else info  # None: the whole table.

        monkeypatch.setattr(sounddevice, "query_devices", query_devices)
        connector = _Connector()
        launcher = _launcher(tmp_path, connector=connector, opener=_Opener())
        call_id = uuid4()
        request: dict[str, object] = {"type": "call_start", "echo_control": "headset"}
        with pytest.raises(OSError, match="no usable default input device"):
            await launcher.launch(call_id, request)
        assert list(tmp_path.iterdir()) == []  # the reservation was undone
        rate_missing = False
        active = await launcher.launch(call_id, request)
        await active.wait_connected(5)
        await active.cancel()
        assert len(connector.connections) == 1
        assert active.status()["trace"] == str(tmp_path / f"call-{call_id.hex}.jsonl")

    async def test_the_microphone_is_open_before_the_agent_answers(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        backend = fake_sounddevice(monkeypatch)
        opener = _Opener()
        launcher = _launcher(tmp_path, connector=_Connector(), opener=opener)
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "echo_control": "aec"}
        )
        (stream,) = backend.created  # opened by launch itself, before any dial
        assert not stream.closed
        await active.wait_connected(5)
        await active.cancel()
        assert stream.closed


class TestDepartureNotSaved:
    """A departure save failure is logged with its cause, never its path."""

    async def test_a_permission_error_logs_the_errno_and_no_path(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        caplog.set_level(logging.WARNING, logger="punt_vox.daemon.voice_call.call_task")

        def refuse(_brief: ReturnBrief, _reported: dict[str, int]) -> None:
            raise PermissionError(
                13, "Permission denied", "/Users/x/calls/departure.json"
            )

        monkeypatch.setattr(ReturnBrief, "depart", refuse)
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path)}
        )
        await active.wait_connected(5)
        while active.running:
            await asyncio.sleep(0.01)
        (line,) = [
            r.message
            for r in caplog.records
            if r.name == "punt_vox.daemon.voice_call.call_task"
        ]
        assert "/Users" not in line
        assert line == (
            "Call departure not saved (PermissionError: [Errno 13] Permission "
            "denied: '<path>', errno 13)"
        )


class TestCancelBeforeFirstStep:
    """A stop that lands before the task's first step still ends the call."""

    async def test_the_microphone_is_released_and_the_status_is_terminal(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No await between launch and cancel: the task body never runs.

        run()'s cleanup never executes, so the launcher's completion path
        must close the input and end the call itself.
        """
        backend = fake_sounddevice(monkeypatch)
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "echo_control": "headset"}
        )
        await active.cancel()
        (stream,) = backend.created
        assert stream.closed
        assert active.status()["state"] == "ended"

    async def test_the_unstarted_call_still_logs_its_end(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.INFO, logger=_LOG)
        fake_sounddevice(monkeypatch)
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "echo_control": "headset"}
        )
        await active.cancel()
        (ended,) = [
            r.message for r in caplog.records if r.message.startswith("Call ended:")
        ]
        assert ended.startswith("Call ended: ended by caller, 0 tool calls")

    async def test_a_cancel_after_the_body_ran_closes_the_input_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When run() ran, its own cleanup owns the close; the callback adds none.

        The one close path is the counted stream's strict teardown, which
        calls the native stream's ``close`` with errors not ignored.
        """
        closes: list[bool] = []

        def count_close(_stream: FakeInputStream, ignore_errors: bool = True) -> None:
            closes.append(ignore_errors)

        monkeypatch.setattr(FakeInputStream, "close", count_close)
        fake_sounddevice(monkeypatch)
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "echo_control": "headset"}
        )
        await asyncio.sleep(0)  # the task takes its first step
        await active.cancel()
        assert closes == [False]

    async def test_the_trace_stream_is_closed_when_the_input_close_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A device that vanished raises from close; the trace file still closes.

        The trace stream outlives the daemon otherwise: nothing else holds
        it once the task is done.
        """
        reserved: list[CallTrace] = []
        reserve = CallTrace.reserve

        def record(directory: Path, call_id: UUID) -> CallTrace:
            trace = reserve(directory, call_id)
            reserved.append(trace)
            return trace

        monkeypatch.setattr(CallTrace, "reserve", record)

        def vanish(_stream: FakeInputStream, ignore_errors: bool = True) -> None:
            # As sounddevice: the error surfaces only to a caller that asks.
            if not ignore_errors:
                raise FakePortAudioError("Error closing stream: Device unavailable")

        monkeypatch.setattr(FakeInputStream, "close", vanish)
        fake_sounddevice(monkeypatch)
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "echo_control": "headset"}
        )
        await active.cancel()
        (trace,) = reserved
        assert trace.stream.closed


class TestBriefRefusal:
    async def test_a_malformed_brief_is_refused_before_any_work(
        self, tmp_path: Path
    ) -> None:
        connector = _Connector()
        launcher = _launcher(tmp_path, connector=connector)
        msg: dict[str, object] = {
            "type": "call_start",
            "script": _script(tmp_path),
            "brief": {"topic": "t", "questions": [{"id": "db"}]},
        }
        with pytest.raises(ValueError, match='brief: question "db" has no ask'):
            await launcher.launch(uuid4(), msg)
        assert connector.connections == []
        assert [p.name for p in tmp_path.iterdir() if p.name != "turn.pcm"] == []

    async def test_a_token_in_the_brief_is_refused_without_echoing_it(
        self, tmp_path: Path
    ) -> None:
        secret = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2"
        msg: dict[str, object] = {
            "type": "call_start",
            "script": _script(tmp_path),
            "brief": {"topic": f"use {secret}"},
        }
        with pytest.raises(ValueError) as failure:
            await _launcher(tmp_path).launch(uuid4(), msg)
        assert secret not in str(failure.value)


class TestHandoffSeal:
    async def test_a_task_cancelled_before_it_ran_is_sealed_partial_with_no_notes(
        self, tmp_path: Path
    ) -> None:
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        msg: dict[str, object] = {
            "type": "call_start",
            "script": _script(tmp_path),
            "brief": {"topic": "the importer database"},
        }
        active = await launcher.launch(uuid4(), msg)
        await active.cancel()  # Before the task's first step.
        handoff = cast("dict[str, object]", active.status()["handoff"])
        assert handoff["status"] == "partial"
        assert handoff["answers"] == []

    @pytest.mark.parametrize(
        "end",
        ["agent", "peer", "caller", "failure", "cancelled_during", "cancelled_before"],
    )
    async def test_a_settled_call_is_never_collecting(
        self, tmp_path: Path, end: str
    ) -> None:
        opener = _EndingOpener(end)
        launcher = _launcher(tmp_path, connector=_Connector(), opener=opener)
        msg: dict[str, object] = {
            "type": "call_start",
            "script": _script(tmp_path),
            "brief": {"topic": "the importer database"},
        }
        active = await launcher.launch(uuid4(), msg)
        if end in {"caller", "cancelled_during"}:
            await active.wait_connected(5)
        if end != "cancelled_before":
            await asyncio.sleep(0.05)
        if end in {"caller", "cancelled_during", "cancelled_before"}:
            await active.cancel()
        while active.running:
            await asyncio.sleep(0.01)
        status = active.status()
        assert status["state"] in {"ended", "failed"}
        handoff = cast("dict[str, object]", status["handoff"])
        assert handoff["status"] in {"complete", "partial"}

    async def test_a_raising_input_close_still_seals_the_handoff(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def vanished() -> None:
            raise OSError("device vanished")

        monkeypatch.setattr(ScriptInput, "close", staticmethod(vanished))
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        active = await launcher.launch(uuid4(), _briefed(tmp_path))
        await active.wait_connected(5)
        while active.running:
            await asyncio.sleep(0.01)
        handoff = cast("dict[str, object]", active.status()["handoff"])
        assert handoff["status"] in {"complete", "partial"}

    async def test_a_raising_input_close_still_seals_a_task_cancelled_before_it_ran(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def vanished() -> None:
            raise OSError("device vanished")

        monkeypatch.setattr(ScriptInput, "close", staticmethod(vanished))
        launcher = _launcher(tmp_path, connector=_Connector(), opener=_Opener())
        active = await launcher.launch(uuid4(), _briefed(tmp_path))
        await active.cancel()
        handoff = cast("dict[str, object]", active.status()["handoff"])
        assert handoff["status"] == "partial"

    async def test_a_seal_that_raises_leaves_the_original_error_and_a_partial_handoff(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        def broken(_handoff: Handoff, _outcome: object) -> None:
            raise ValueError("secret-note-text exploded")

        original = Handoff.seal
        calls: list[object] = []

        def flaky(handoff: Handoff, outcome: CallOutcome) -> None:
            if not calls:
                calls.append(outcome)
                broken(handoff, outcome)
            original(handoff, outcome)

        monkeypatch.setattr(Handoff, "seal", flaky)
        caplog.set_level(logging.WARNING)
        launcher = _launcher(
            tmp_path, connector=_Connector(), opener=_Opener(), hold_music=_Boom()
        )
        active = await launcher.launch(uuid4(), _briefed(tmp_path))
        await asyncio.sleep(0.1)
        await active.cancel()
        status = active.status()
        assert "boom" in str(status["error"])
        handoff = cast("dict[str, object]", status["handoff"])
        assert handoff["status"] == "partial"
        assert "secret-note-text" not in caplog.text
        assert "Call handoff could not be sealed" in caplog.text


class _Boom:
    """Hold music whose entry fails, so the task ends with an exception."""

    def __call__(self) -> AbstractContextManager[None]:
        return self

    def __enter__(self) -> None:
        raise RuntimeError("boom")

    def __exit__(self, *exc_info: object) -> None:
        return None


def _briefed(tmp_path: Path) -> dict[str, object]:
    return {
        "type": "call_start",
        "script": _script(tmp_path),
        "brief": {"topic": "the importer database"},
    }


class _EndingOpener(_Opener):
    """A peer that ends the call the way ``end`` names."""

    def __init__(self, end: str) -> None:
        super().__init__()
        self._end = end

    @asynccontextmanager
    async def __call__(
        self, url: str, options: SessionOptions, *, trace: EventTrace
    ) -> AsyncGenerator[_HangUp]:
        if self._end == "failure":
            raise ConvAIError("the stream broke")
        if self._end == "cancelled_during":
            await asyncio.sleep(30)
        peer = _AgentEnds() if self._end == "agent" else _HangUp()
        if self._end in {"caller", "cancelled_before"}:
            peer = _Silent()
        yield peer


class _AgentEnds(_HangUp):
    def __init__(self) -> None:
        super().__init__()
        self._sent = False

    async def receive(self) -> object:
        await asyncio.sleep(0.01)
        if self._sent:
            raise EOFError
        self._sent = True
        return AgentToolResponse("end_1", False, "end_call", "system")


class _Silent(_HangUp):
    async def receive(self) -> object:
        await asyncio.sleep(30)
        raise EOFError


class TestSessionCall:
    async def test_a_session_id_with_context_opens_the_call_mid_thread(
        self, tmp_path: Path
    ) -> None:
        opener = _Opener()
        launcher = _launcher(
            tmp_path,
            connector=_Connector(),
            opener=opener,
            sessions=FakeSessions(abc=snapshot()),
        )
        active = await launcher.launch(
            uuid4(),
            {"type": "call_start", "script": _script(tmp_path), "session_id": "abc"},
        )
        await active.wait_connected(5)
        await active.cancel()
        (_, options) = opener.dials[0]
        assert "fix the flaky importer test" in options.prompt
        assert options.first_message is not None
        assert "Hi, it's Vox" not in options.first_message

    async def test_an_unknown_session_id_keeps_the_greeting(
        self, tmp_path: Path
    ) -> None:
        opener = _Opener()
        launcher = _launcher(tmp_path, connector=_Connector(), opener=opener)
        active = await launcher.launch(
            uuid4(),
            {"type": "call_start", "script": _script(tmp_path), "session_id": "none"},
        )
        await active.wait_connected(5)
        await active.cancel()
        (_, options) = opener.dials[0]
        assert options.first_message is not None
        assert options.first_message.startswith("Hi, it's Vox")
        assert "coding session" not in options.prompt.split("\n")[0]

    async def test_a_session_id_that_is_not_a_string_is_refused_before_any_work(
        self, tmp_path: Path
    ) -> None:
        connector = _Connector()
        launcher = _launcher(tmp_path, connector=connector)
        with pytest.raises(ValueError, match="requires a valid session_id"):
            await launcher.launch(
                uuid4(),
                {"type": "call_start", "script": _script(tmp_path), "session_id": 7},
            )
        assert connector.connections == []
        assert [p.name for p in tmp_path.iterdir()] == ["turn.pcm"]


class TestContextMode:
    async def _status(
        self, tmp_path: Path, msg: dict[str, object], sessions: FakeSessions
    ) -> dict[str, object]:
        launcher = _launcher(
            tmp_path, connector=_Connector(), opener=_Opener(), sessions=sessions
        )
        active = await launcher.launch(
            uuid4(), {"type": "call_start", "script": _script(tmp_path), **msg}
        )
        status = active.status()
        await active.wait_connected(5)
        await active.cancel()
        return status

    async def test_the_start_status_names_a_session_call(self, tmp_path: Path) -> None:
        status = await self._status(
            tmp_path, {"session_id": "abc"}, FakeSessions(abc=snapshot())
        )
        assert status["context"] == "session"

    @pytest.mark.parametrize(
        ("msg", "mode"),
        [
            ({}, "fresh:no-session-id"),
            ({"session_id": "gone"}, "fresh:no-context"),
        ],
    )
    async def test_the_start_status_names_why_a_call_is_fresh(
        self, tmp_path: Path, msg: dict[str, object], mode: str
    ) -> None:
        assert (await self._status(tmp_path, msg, FakeSessions()))["context"] == mode
