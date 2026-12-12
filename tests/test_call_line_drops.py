"""Chimes, speech and recordings yield to a voice call, at admission and at playback."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from test_call_line import ended_call, live_call

from punt_vox import client as client_module
from punt_vox.types_synthesis import SynthesisSpec
from punt_vox.voxd.call_line import CallDroppedError, CallLine
from punt_vox.voxd.chimes import ChimeResolver
from punt_vox.voxd.dedup import ChimeDedup, OnceDedup
from punt_vox.voxd.play_handler import PlayHandler
from punt_vox.voxd.playback import PlaybackItem, PlaybackQueue
from punt_vox.voxd.synthesis import SynthesisPipeline
from punt_vox.voxd.synthesis_result import SynthesisOutcome
from punt_vox.voxd.synthesize_handler import SynthesizeHandler
from punt_vox.voxd.system_handlers import ChimeHandler
from punt_vox.voxd.turn import ACK_S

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

    def socket(self) -> WebSocket:
        return cast("WebSocket", self)


@dataclass
class _Speaker:
    """A real playback queue and the files its player was asked to play."""

    queue: PlaybackQueue
    played: list[Path] = field(default_factory=list[Path])


@pytest.fixture
async def speaker(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[_Speaker]:
    pq = PlaybackQueue()
    heard = _Speaker(pq)

    async def _play(
        self: PlaybackQueue, path: Path, claim: Callable[[], bool] | None = None
    ) -> None:
        del self
        if claim is not None and not claim():  # As the real player does.
            raise CallDroppedError
        heard.played.append(path)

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
        playback=PlaybackQueue(),
        once_dedup=OnceDedup(),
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
    assert ws.bodies() == [_DROPPED]
    synthesis.synthesize_to_file.assert_not_called()
    synthesis.try_direct_play.assert_not_called()


@pytest.mark.asyncio
async def test_direct_play_that_waited_out_a_call_replies_dropped() -> None:
    line, ws = CallLine(), _Ws()
    synthesis = MagicMock(spec=SynthesisPipeline)
    synthesis.try_direct_play = AsyncMock(return_value=CallDroppedError())
    await _speech(synthesis, line)(_SPEECH_MSG, ws.socket())
    assert ws.bodies() == [_DROPPED]


@pytest.mark.asyncio
async def test_direct_play_admitted_before_a_call_does_not_play_after_it() -> None:
    line = CallLine()
    admission = line.admit()
    await ended_call(line)
    pipeline = SynthesisPipeline(playback_mutex=asyncio.Lock())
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
        call_line=line,
    )
    msg: dict[str, object] = {"id": "s2", "text": "hello", "provider": "elevenlabs"}
    await _while_a_call_begins_and_ends(
        speaker, line, lambda: handler(msg, ws.socket())
    )
    assert ws.bodies() == [_DROPPED]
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
    pipeline = SynthesisPipeline(playback_mutex=mutex)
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
    queue = PlaybackQueue()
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
    assert item.turn.dropped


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
async def test_a_chime_behind_a_long_backlog_is_acknowledged_within_the_deadline(
    speaker: _Speaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(ACK_S, "chime", 0.1)
    ws = _Ws()
    handler = _chime(speaker, CallLine())
    async with speaker.queue.mutex:  # Earlier audio keeps the output busy.
        task = asyncio.create_task(handler({"signal": "done"}, ws.socket()))
        await asyncio.sleep(0.5)
        assert ws.types() == ["playing"]
    await asyncio.wait_for(task, timeout=5)
    assert ws.types() == ["playing", "done"]


@pytest.mark.asyncio
async def test_speech_behind_a_long_backlog_is_acknowledged_within_the_deadline(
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
        call_line=CallLine(),
    )
    msg: dict[str, object] = {"id": "s4", "text": "hello", "provider": "elevenlabs"}
    async with speaker.queue.mutex:
        task = asyncio.create_task(handler(msg, ws.socket()))
        await asyncio.sleep(0.5)
        assert ws.types() == ["playing"]
    await asyncio.wait_for(task, timeout=5)
    assert ws.types() == ["playing", "done"]


def test_the_ack_deadlines_are_shorter_than_the_client_timeouts() -> None:
    assert ACK_S["chime"] < client_module._TIMEOUT_SHORT  # pyright: ignore[reportPrivateUsage]
    assert ACK_S["speech"] < client_module._TIMEOUT_SYNTHESIS  # pyright: ignore[reportPrivateUsage]
