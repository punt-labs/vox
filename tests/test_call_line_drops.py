"""Chimes, speech and recordings yield to a voice call, at admission and at playback."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from _speech_defaults import held_defaults
from test_call_line import ended_call, live_call

from punt_vox.client import vox_client as client_module
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.daemon.call_line import Admission, CallDroppedError, CallLine
from punt_vox.daemon.chimes import ChimeResolver
from punt_vox.daemon.dedup import ChimeDedup, OnceDedup
from punt_vox.daemon.output_discard import OutputDiscard
from punt_vox.daemon.play_handler import PlayHandler
from punt_vox.daemon.playback import PlaybackItem, PlaybackQueue
from punt_vox.daemon.playback_result import PlaybackResult
from punt_vox.daemon.synthesis import SynthesisPipeline
from punt_vox.daemon.synthesis_backend import SynthesisBackend
from punt_vox.daemon.synthesis_result import SynthesisOutcome
from punt_vox.daemon.synthesize_handler import SynthesizeHandler
from punt_vox.daemon.system_handlers import ChimeHandler
from punt_vox.daemon.system_playback_host import SystemPlaybackHost
from punt_vox.daemon.turn import ACK_S, Turn

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Coroutine

    from starlette.websockets import WebSocket

_DROPPED = {"type": "done", "dropped": "voice_call"}
_SPEECH_MSG: dict[str, object] = {"id": "s1", "text": "hello", "provider": "espeak"}


class _Ws:
    """Collect what a handler sends on a websocket."""

    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []

    async def send_json(self, payload: dict[str, object]) -> None:
        self.sent.append(payload)

    def bodies(self) -> list[dict[str, object]]:
        return [{k: v for k, v in f.items() if k != "id"} for f in self.sent]

    def types(self) -> list[object]:
        return [frame["type"] for frame in self.sent]

    def has_replied(self) -> bool:
        return bool(self.sent)

    def socket(self) -> WebSocket:
        return cast("WebSocket", self)


@dataclass
class _Speaker:
    """A real playback queue and the files its player was asked to play."""

    queue: PlaybackQueue
    played: list[Path] = field(default_factory=list[Path])


@pytest.fixture
async def speaker(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[_Speaker]:
    pq = PlaybackQueue(SystemPlaybackHost())
    heard = _Speaker(pq)

    async def _play(
        self: PlaybackQueue, path: Path, claim: Callable[[], bool] | None = None
    ) -> None:
        if claim is not None and not claim():  # As the real player does.
            raise CallDroppedError
        heard.played.append(path)
        self.record(PlaybackResult(path, 0, 1.0, ""))

    monkeypatch.setattr(PlaybackQueue, "play_audio", _play)
    consumer = asyncio.create_task(pq.consumer())
    yield heard
    consumer.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await consumer


def _chime(heard: _Speaker, line: CallLine) -> ChimeHandler:
    return ChimeHandler(
        chimes=ChimeResolver(),
        chime_dedup=ChimeDedup(),
        playback=heard.queue,
        call_line=line,
    )


@pytest.mark.asyncio
async def test_a_chime_during_a_call_is_dropped_and_replies_dropped(
    speaker: _Speaker,
) -> None:
    line, ws = CallLine(), _Ws()
    async with live_call(line):
        await _chime(speaker, line)({"signal": "done"}, ws.socket())
    assert ws.bodies() == [_DROPPED]
    assert speaker.played == []


@pytest.mark.asyncio
async def test_a_dropped_chime_does_not_arm_the_dedup_window(
    speaker: _Speaker,
) -> None:
    line, ws = CallLine(), _Ws()
    handler = _chime(speaker, line)
    async with live_call(line):
        await handler({"signal": "done"}, _Ws().socket())
    await handler({"signal": "done"}, ws.socket())
    assert ws.types() == ["playing", "done"]
    assert len(speaker.played) == 1


@pytest.mark.asyncio
async def test_a_chime_admitted_before_a_call_is_dropped_when_its_turn_comes(
    speaker: _Speaker,
) -> None:
    line = CallLine()
    item = PlaybackItem(
        path=Path("chime.mp3"),
        request_id="chime:done",
        notify=asyncio.Event(),
        admission=line.admit(),
        outcome=asyncio.get_running_loop().create_future(),
    )
    await ended_call(line)  # The call began and ended while the item waited.
    await speaker.queue.enqueue(item)
    await asyncio.wait_for(item.notify.wait(), timeout=5)
    assert speaker.played == []
    assert item.outcome is not None
    assert not item.outcome.result().ok


@pytest.mark.asyncio
async def test_a_recording_played_during_a_call_is_dropped(speaker: _Speaker) -> None:
    line, ws = CallLine(), _Ws()
    store = MagicMock()
    store.resolve_ref.return_value = Path(__file__)
    async with live_call(line):
        await PlayHandler(playback=speaker.queue, store=store, call_line=line)(
            {"type": "play", "id": "p1", "ref": "a.mp3"}, ws.socket()
        )
    assert ws.bodies() == [_DROPPED]
    assert speaker.played == []


def _speech(synthesis: SynthesisPipeline, line: CallLine) -> SynthesizeHandler:
    return SynthesizeHandler(
        synthesis=synthesis,
        playback=PlaybackQueue(SystemPlaybackHost()),
        once_dedup=OnceDedup(),
        defaults=held_defaults(),
        call_line=line,
    )


@pytest.mark.asyncio
async def test_speech_during_a_call_is_dropped_before_synthesis() -> None:
    line, ws = CallLine(), _Ws()
    synthesis = MagicMock(spec=SynthesisPipeline)
    synthesis.synthesize_to_file = AsyncMock()
    synthesis.try_direct_play = AsyncMock()
    async with live_call(line):
        await _speech(synthesis, line)(_SPEECH_MSG, ws.socket())
    assert ws.bodies() == [{**_DROPPED, "provider": "espeak"}]
    synthesis.synthesize_to_file.assert_not_called()
    synthesis.try_direct_play.assert_not_called()


@pytest.mark.asyncio
async def test_speech_during_a_call_is_dropped_when_no_provider_is_usable() -> None:
    """The drop decision precedes the defaults fill.

    A host that can speak with nothing still answers a call-time request as
    dropped, not as a fault.
    """
    line, ws = CallLine(), _Ws()
    synthesis = MagicMock(spec=SynthesisPipeline)
    handler = SynthesizeHandler(
        synthesis=synthesis,
        playback=PlaybackQueue(SystemPlaybackHost()),
        once_dedup=OnceDedup(),
        defaults=held_defaults(None),
        call_line=line,
    )
    async with live_call(line):
        await handler({"id": "s1", "text": "hello", "provider": "espeak"}, ws.socket())
    assert ws.bodies() == [{**_DROPPED, "provider": "espeak"}]


@pytest.mark.asyncio
async def test_direct_play_that_waited_out_a_call_replies_dropped() -> None:
    line, ws = CallLine(), _Ws()
    synthesis = MagicMock(spec=SynthesisPipeline)
    synthesis.try_direct_play = AsyncMock(return_value=CallDroppedError())
    await _speech(synthesis, line)(_SPEECH_MSG, ws.socket())
    assert ws.bodies() == [{**_DROPPED, "provider": "espeak"}]


@pytest.mark.asyncio
async def test_direct_play_admitted_before_a_call_does_not_play_after_it() -> None:
    line = CallLine()
    admission = line.admit()
    await ended_call(line)
    pipeline = SynthesisPipeline(
        backend=SynthesisBackend(),
        discards=OutputDiscard,
        playback_mutex=asyncio.Lock(),
    )
    result = await pipeline.try_direct_play(
        "hello",
        SynthesisSpec(provider="espeak"),
        admission=admission,
        record_result=MagicMock(),
    )
    assert isinstance(result, CallDroppedError)


async def _while_a_call_begins_and_ends(
    heard: _Speaker,
    line: CallLine,
    request: Callable[[], Coroutine[object, object, None]],
) -> None:
    """Run ``request``; its item waits behind busy output as a call comes and goes."""
    async with heard.queue.mutex:
        task = asyncio.create_task(request())
        await asyncio.sleep(0.05)  # Long enough for the handler to queue its item.
        await ended_call(line)
    await asyncio.wait_for(task, timeout=5)


@pytest.mark.asyncio
async def test_queued_speech_dropped_by_a_call_replies_dropped_not_playing(
    speaker: _Speaker,
) -> None:
    line, ws = CallLine(), _Ws()
    synthesis = MagicMock(spec=SynthesisPipeline)
    synthesis.synthesize_to_file = AsyncMock(
        return_value=SynthesisOutcome(path=Path("speech.mp3"), cached=False)
    )
    handler = SynthesizeHandler(
        synthesis=synthesis,
        playback=speaker.queue,
        once_dedup=OnceDedup(),
        defaults=held_defaults(),
        call_line=line,
    )
    msg: dict[str, object] = {"id": "s2", "text": "hello", "provider": "elevenlabs"}
    await _while_a_call_begins_and_ends(
        speaker, line, lambda: handler(msg, ws.socket())
    )
    assert ws.bodies() == [{**_DROPPED, "provider": "elevenlabs"}]
    assert speaker.played == []


@pytest.mark.asyncio
async def test_a_queued_chime_dropped_by_a_call_replies_dropped_not_playing(
    speaker: _Speaker,
) -> None:
    line, ws = CallLine(), _Ws()
    handler = _chime(speaker, line)
    await _while_a_call_begins_and_ends(
        speaker, line, lambda: handler({"signal": "done"}, ws.socket())
    )
    assert ws.bodies() == [_DROPPED]
    assert speaker.played == []


@pytest.mark.asyncio
async def test_a_queued_recording_dropped_by_a_call_replies_dropped_not_a_fault(
    speaker: _Speaker, caplog: pytest.LogCaptureFixture
) -> None:
    line, ws = CallLine(), _Ws()
    store = MagicMock()
    store.resolve_ref.return_value = Path(__file__)
    handler = PlayHandler(playback=speaker.queue, store=store, call_line=line)
    msg: dict[str, object] = {"type": "play", "id": "p2", "ref": "a.mp3"}
    with caplog.at_level(logging.ERROR):
        await _while_a_call_begins_and_ends(
            speaker, line, lambda: handler(msg, ws.socket())
        )
    assert ws.bodies() == [{"type": "playing"}, _DROPPED]
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


@pytest.mark.asyncio
async def test_direct_play_admitted_before_a_call_is_dropped_without_waiting() -> None:
    line = CallLine()
    admission = line.admit()
    await ended_call(line)
    mutex = asyncio.Lock()
    pipeline = SynthesisPipeline(
        backend=SynthesisBackend(), discards=OutputDiscard, playback_mutex=mutex
    )
    async with mutex:  # Another utterance holds the output; waiting would stall.
        result = await asyncio.wait_for(
            pipeline.try_direct_play(
                "hello",
                SynthesisSpec(provider="espeak"),
                admission=admission,
                record_result=MagicMock(),
            ),
            timeout=1,
        )
    assert isinstance(result, CallDroppedError)


@pytest.mark.asyncio
async def test_a_call_that_attaches_during_the_duration_probe_stops_the_player(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    line = CallLine()
    audio = tmp_path / "speech.mp3"
    audio.write_bytes(b"audio")
    spawned = AsyncMock(return_value=(0, 1.0, ""))

    async def probe(self: PlaybackQueue, path: Path) -> float:
        del self, path
        await ended_call(line)  # The call began and ended while the probe ran.
        return 1.0

    monkeypatch.setattr(PlaybackQueue, "_compute_timeout", probe)
    monkeypatch.setattr(PlaybackQueue, "_spawn_and_wait", spawned)
    loop = asyncio.get_running_loop()
    item = PlaybackItem(
        path=audio,
        request_id="s3",
        notify=asyncio.Event(),
        admission=line.admit(),
        outcome=loop.create_future(),
    )
    queue = PlaybackQueue(SystemPlaybackHost())
    consumer = asyncio.create_task(queue.consumer())
    try:
        await queue.enqueue(item)
        await asyncio.wait_for(item.notify.wait(), timeout=5)
    finally:
        consumer.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await consumer
    assert spawned.await_count == 0
    assert item.outcome is not None
    assert item.outcome.result().dropped
    assert item.turn.outcome == "dropped"


@pytest.mark.asyncio
async def test_a_dropped_chime_does_not_silence_the_same_chime_that_follows(
    speaker: _Speaker,
) -> None:
    line, first, second = CallLine(), _Ws(), _Ws()
    handler = _chime(speaker, line)
    await _while_a_call_begins_and_ends(
        speaker, line, lambda: handler({"signal": "done"}, first.socket())
    )
    await handler({"signal": "done"}, second.socket())
    assert first.bodies() == [_DROPPED]
    assert second.types() == ["playing", "done"]
    assert len(speaker.played) == 1


@pytest.mark.asyncio
async def test_a_chime_a_call_dropped_is_logged_as_dropped_not_as_played(
    speaker: _Speaker, caplog: pytest.LogCaptureFixture
) -> None:
    line, ws = CallLine(), _Ws()
    handler = _chime(speaker, line)
    with caplog.at_level(logging.INFO):
        await _while_a_call_begins_and_ends(
            speaker, line, lambda: handler({"signal": "done"}, ws.socket())
        )
    assert "Dropped playback chime_done" in caplog.text
    assert "played chime" not in caplog.text


@pytest.mark.asyncio
async def test_a_chime_that_played_is_logged_as_played(
    speaker: _Speaker, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        await _chime(speaker, CallLine())({"signal": "done"}, _Ws().socket())
    assert "played chime: done" in caplog.text


@pytest.mark.asyncio
async def test_a_chime_behind_a_long_backlog_is_answered_queued_within_the_budget(
    speaker: _Speaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(ACK_S, "chime", 0.1)
    ws = _Ws()
    handler = _chime(speaker, CallLine())
    async with speaker.queue.mutex:  # Earlier audio keeps the output busy.
        task = asyncio.create_task(handler({"signal": "done"}, ws.socket()))
        await asyncio.sleep(0.5)
        assert ws.types() == ["queued"]
    await asyncio.wait_for(task, timeout=5)
    assert ws.types() == ["queued", "done"]


@pytest.mark.asyncio
async def test_speech_behind_a_long_backlog_is_answered_queued_within_the_budget(
    speaker: _Speaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(ACK_S, "speech", 0.1)
    ws = _Ws()
    synthesis = MagicMock(spec=SynthesisPipeline)
    synthesis.synthesize_to_file = AsyncMock(
        return_value=SynthesisOutcome(path=Path("speech.mp3"), cached=False)
    )
    handler = SynthesizeHandler(
        synthesis=synthesis,
        playback=speaker.queue,
        once_dedup=OnceDedup(),
        defaults=held_defaults(),
        call_line=CallLine(),
    )
    msg: dict[str, object] = {"id": "s4", "text": "hello", "provider": "elevenlabs"}
    async with speaker.queue.mutex:
        task = asyncio.create_task(handler(msg, ws.socket()))
        await asyncio.sleep(0.5)
        assert ws.types() == ["queued"]
    await asyncio.wait_for(task, timeout=5)
    assert ws.types() == ["queued", "done"]


def test_the_ack_deadlines_are_shorter_than_the_client_timeouts() -> None:
    assert ACK_S["chime"] < client_module._TIMEOUT_SHORT  # pyright: ignore[reportPrivateUsage]
    assert ACK_S["speech"] < client_module._TIMEOUT_SYNTHESIS  # pyright: ignore[reportPrivateUsage]


def _speech_handler(speaker: _Speaker, names: list[str]) -> SynthesizeHandler:
    synthesis = MagicMock(spec=SynthesisPipeline)

    async def synthesize_to_file(*_args: object, **_kwargs: object) -> SynthesisOutcome:
        return SynthesisOutcome(path=Path(names.pop(0)), cached=False)

    synthesis.synthesize_to_file = synthesize_to_file
    return SynthesizeHandler(
        synthesis=synthesis,
        playback=speaker.queue,
        once_dedup=OnceDedup(),
        defaults=held_defaults(),
        call_line=CallLine(),
    )


@pytest.mark.asyncio
async def test_the_speech_budget_counts_from_receipt_not_from_synthesis_end() -> None:
    line = CallLine()
    old = Admission(line, 0, received_at=time.monotonic() - ACK_S["speech"] - 5)
    state = await asyncio.wait_for(Turn().wait("speech", old), timeout=1)
    assert state == "pending"


@pytest.mark.asyncio
async def test_a_turn_settled_before_its_budget_ended_reports_how_it_settled() -> None:
    held, dropped = Turn(), Turn()
    held.settle("held")
    dropped.settle("dropped")
    admission = CallLine().admit()
    assert await held.wait("chime", admission) == "held"
    assert await dropped.wait("chime", admission) == "dropped"


@pytest.mark.asyncio
async def test_a_chime_dropped_after_it_was_answered_queued_logs_a_warning(
    speaker: _Speaker,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setitem(ACK_S, "chime", 0.01)
    line, ws = CallLine(), _Ws()
    handler = _chime(speaker, line)
    with caplog.at_level(logging.WARNING):
        await _while_a_call_begins_and_ends(
            speaker, line, lambda: handler({"signal": "done"}, ws.socket())
        )
    assert ws.types() == ["queued", "done"]
    assert ws.bodies()[-1] == _DROPPED
    assert "queued, then dropped by a call" in caplog.text


@pytest.mark.asyncio
async def test_speech_dropped_after_it_was_answered_queued_logs_a_warning(
    speaker: _Speaker,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setitem(ACK_S, "speech", 0.01)
    line, ws = CallLine(), _Ws()
    handler = _speech_handler(speaker, ["speech.mp3"])
    handler = SynthesizeHandler(
        synthesis=handler._synthesis,  # pyright: ignore[reportPrivateUsage]
        playback=speaker.queue,
        once_dedup=OnceDedup(),
        defaults=held_defaults(),
        call_line=line,
    )
    msg: dict[str, object] = {"id": "s5", "text": "hello", "provider": "elevenlabs"}
    with caplog.at_level(logging.WARNING):
        await _while_a_call_begins_and_ends(
            speaker, line, lambda: handler(msg, ws.socket())
        )
    assert ws.types() == ["queued", "done"]
    assert ws.bodies()[-1] == {**_DROPPED, "provider": "elevenlabs"}
    assert "queued, then dropped by a call" in caplog.text


@pytest.mark.asyncio
async def test_a_meeting_batch_behind_a_backlog_gets_every_segment_in_order(
    speaker: _Speaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(ACK_S, "speech", 0.05)
    names = ["one.mp3", "two.mp3", "three.mp3"]
    handler = _speech_handler(speaker, list(names))
    sockets = [_Ws() for _ in names]
    tasks: list[asyncio.Task[None]] = []
    async with speaker.queue.mutex:  # A long recording holds the output.
        for n, ws in enumerate(sockets):
            msg: dict[str, object] = {"id": f"m{n}", "text": f"line {n}"}
            tasks.append(asyncio.create_task(handler(msg, ws.socket())))
            # The caller sends the next segment once this one is acknowledged.
            await _until(ws.has_replied, f"segment {n} acknowledged")
    await asyncio.wait_for(asyncio.gather(*tasks), timeout=5)
    assert [ws.types() for ws in sockets] == [["queued", "done"]] * 3
    assert [path.name for path in speaker.played] == names


@pytest.mark.asyncio
async def test_a_stale_item_costs_the_call_no_duration_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    line = CallLine()
    audio = tmp_path / "speech.mp3"
    audio.write_bytes(b"audio")
    admission = line.admit()
    await ended_call(line)  # A call began and ended while the item waited.
    probed = AsyncMock(return_value=1.0)
    monkeypatch.setattr(PlaybackQueue, "_compute_timeout", probed)
    loop = asyncio.get_running_loop()
    item = PlaybackItem(
        path=audio,
        request_id="s6",
        notify=asyncio.Event(),
        admission=admission,
        outcome=loop.create_future(),
    )
    queue = PlaybackQueue(SystemPlaybackHost())
    consumer = asyncio.create_task(queue.consumer())
    try:
        await queue.enqueue(item)
        await asyncio.wait_for(item.notify.wait(), timeout=5)
    finally:
        consumer.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await consumer
    assert probed.await_count == 0
    assert item.turn.outcome == "dropped"


def test_an_older_chime_dropped_after_a_replacement_keeps_the_replacement_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = iter([100.0, 106.0, 107.0])
    monkeypatch.setattr("punt_vox.daemon.dedup.time.monotonic", lambda: next(clock))
    dedup = ChimeDedup()  # A 5 s window.
    older = dedup.reserve("done")  # 100.0: queued, still waiting
    replacement = dedup.reserve("done")  # 106.0: its window has expired
    assert older is not None
    assert replacement is not None
    older()  # The older chime is dropped now.
    assert dedup.reserve("done") is None  # 107.0: the replacement still holds


async def _until(done: Callable[[], bool], what: str, within_s: float = 10.0) -> None:
    """Poll until ``done()``; fail with ``what`` once ``within_s`` has passed."""
    deadline = time.monotonic() + within_s
    while not done():
        assert time.monotonic() < deadline, f"timed out waiting for: {what}"
        await asyncio.sleep(0.01)


def _failing_player(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail(
        self: PlaybackQueue, path: Path, claim: Callable[[], bool] | None = None
    ) -> None:
        del self, path, claim
        raise RuntimeError("the player could not start")  # Before any claim.

    monkeypatch.setattr(PlaybackQueue, "play_audio", fail)


@pytest.mark.asyncio
async def test_a_chime_that_failed_before_reaching_the_player_is_not_acked_playing(
    speaker: _Speaker,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _failing_player(monkeypatch)
    ws = _Ws()
    with caplog.at_level(logging.INFO):
        await _chime(speaker, CallLine())({"signal": "done"}, ws.socket())
    assert ws.types() == ["error"]
    assert "played chime" not in caplog.text


@pytest.mark.asyncio
async def test_speech_that_failed_before_reaching_the_player_is_not_acked_playing(
    speaker: _Speaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    _failing_player(monkeypatch)
    ws = _Ws()
    handler = _speech_handler(speaker, ["speech.mp3"])
    msg: dict[str, object] = {"id": "f1", "text": "hello", "provider": "elevenlabs"}
    await handler(msg, ws.socket())
    assert ws.types() == ["error"]
