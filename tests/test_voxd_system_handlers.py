"""Tests for punt_vox.daemon.system_handlers -- the chime handler's INFO budget."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest
from elevenlabs.core import ApiError
from starlette.websockets import WebSocketDisconnect

from punt_vox.daemon.call_line import CallLine
from punt_vox.daemon.chimes import ChimeResolver
from punt_vox.daemon.dedup import ChimeDedup
from punt_vox.daemon.health import DaemonHealth
from punt_vox.daemon.output_health import OutputHealth
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.playback_result import PlaybackResult
from punt_vox.daemon.providers.elevenlabs import ElevenLabsProvider
from punt_vox.daemon.system_handlers import (
    ChimeHandler,
    HealthHandler,
    VoicesHandler,
)
from punt_vox.daemon.system_playback_host import SystemPlaybackHost

if TYPE_CHECKING:
    from collections.abc import Iterator

    from starlette.websockets import WebSocket


class _CollectingWs:
    """A fake websocket that records the frames the handler sends."""

    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []

    async def send_json(self, data: dict[str, object]) -> None:
        self.sent.append(data)


class TestChimeInfoBudget:
    """A chime emits exactly one INFO line across the whole path."""

    @pytest.fixture
    def _silent_playback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> Iterator[PlaybackQueue]:
        """A PlaybackQueue whose consumer runs but plays no real audio."""

        async def _noop(self: PlaybackQueue, path: Path, **_kw: object) -> None:
            self.record(PlaybackResult(path, 0, 1.0, ""))

        monkeypatch.setattr(PlaybackQueue, "play_audio", _noop)
        yield PlaybackQueue(SystemPlaybackHost())

    @pytest.mark.asyncio
    async def test_chime_emits_single_info(
        self, _silent_playback: PlaybackQueue, caplog: pytest.LogCaptureFixture
    ) -> None:
        pb = _silent_playback
        handler = ChimeHandler(
            chimes=ChimeResolver(),
            chime_dedup=ChimeDedup(),
            playback=pb,
            call_line=CallLine(),
        )
        consumer = asyncio.create_task(pb.consumer())
        ws = _CollectingWs()
        try:
            with caplog.at_level(logging.INFO, logger="punt_vox.daemon"):
                await asyncio.wait_for(
                    handler({"signal": "done"}, cast("WebSocket", ws)), timeout=5.0
                )
        finally:
            consumer.cancel()
            # Await the cancellation so the loop reaps the task -- no leaked
            # "Task was destroyed but it is pending" warning.
            with contextlib.suppress(asyncio.CancelledError):
                await consumer

        infos = [
            r
            for r in caplog.records
            if r.levelno == logging.INFO and r.name == "punt_vox.daemon.system_handlers"
        ]
        assert len(infos) == 1
        assert infos[0].getMessage() == "played chime: done"

    @pytest.mark.asyncio
    async def test_deduped_chime_logs_no_info(
        self, _silent_playback: PlaybackQueue, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A duplicate chime is a DEBUG no-op, not an INFO line."""
        pb = _silent_playback
        dedup = ChimeDedup()
        dedup.reserve("done")  # first call arms the dedup window
        handler = ChimeHandler(
            chimes=ChimeResolver(), chime_dedup=dedup, playback=pb, call_line=CallLine()
        )
        ws = _CollectingWs()
        with caplog.at_level(logging.INFO, logger="punt_vox.daemon"):
            await handler({"signal": "done"}, cast("WebSocket", ws))

        infos = [
            r
            for r in caplog.records
            if r.levelno == logging.INFO and r.name == "punt_vox.daemon.system_handlers"
        ]
        assert infos == []  # deduped -> DEBUG only
        assert ws.sent == [{"type": "done", "id": ""}]


class _GoneWs:
    """A websocket whose every send raises as though the peer had disconnected."""

    async def send_json(self, _payload: dict[str, object]) -> None:
        raise WebSocketDisconnect(code=1006)


class TestChimeReply:
    """The chime handler replies through WireReply -- classified, gone-peer-safe."""

    @pytest.mark.asyncio
    async def test_unknown_chime_is_a_rejected_error_frame(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An unknown chime signal returns an id-stamped error frame, audited.

        Routed through WireReply.error, it audits at WARNING "rejected op" (the
        client asked for a chime that does not exist) and never enqueues.
        """
        handler = ChimeHandler(
            chimes=ChimeResolver(),
            chime_dedup=ChimeDedup(),
            playback=PlaybackQueue(SystemPlaybackHost()),
            call_line=CallLine(),
        )
        ws = _CollectingWs()
        with caplog.at_level(logging.DEBUG, logger="punt_vox"):
            await handler(
                {"id": "c9", "signal": "no-such-chime"}, cast("WebSocket", ws)
            )

        assert ws.sent[-1]["type"] == "error"
        assert ws.sent[-1]["id"] == "c9"
        assert "unknown chime" in str(ws.sent[-1]["message"])
        assert any("rejected op" in r.getMessage() for r in caplog.records)
        assert "no-such-chime" not in caplog.text
        [record] = [
            r
            for r in caplog.records
            if r.name == "punt_vox.daemon.wire_reply" and r.levelno >= logging.WARNING
        ]
        assert record.getMessage() == "rejected op id='c9': invalid_request"
        assert record.exc_info is None

    @pytest.mark.asyncio
    async def test_gone_peer_during_reply_does_not_raise(self) -> None:
        """A peer gone while the handler replies is absorbed by WireReply.

        An unknown chime drives the reply; the disconnect-safe send turns the
        gone peer into a clean no-op instead of a raw send_json raising into the
        router's broad guard. Reaching the end without an exception is the check.
        """
        await ChimeHandler(
            chimes=ChimeResolver(),
            chime_dedup=ChimeDedup(),
            playback=PlaybackQueue(SystemPlaybackHost()),
            call_line=CallLine(),
        )({"id": "c1", "signal": "no-such-chime"}, cast("WebSocket", _GoneWs()))

    @pytest.mark.asyncio
    async def test_chime_enqueues_and_survives_gone_peer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A known chime still enqueues even when the peer has gone mid-reply.

        The playback item is queued before the 'playing'/'done' frames, so a
        disconnected peer must not stop the chime from playing -- the gone-peer
        send is a no-op, and the enqueued item still reaches the consumer.
        """
        played: list[Path] = []

        async def _record(self: PlaybackQueue, path: Path, **_kw: object) -> None:
            played.append(path)
            self.record(PlaybackResult(path, 0, 1.0, ""))

        monkeypatch.setattr(PlaybackQueue, "play_audio", _record)
        pb = PlaybackQueue(SystemPlaybackHost())
        consumer = asyncio.create_task(pb.consumer())
        try:
            await asyncio.wait_for(
                ChimeHandler(
                    chimes=ChimeResolver(),
                    chime_dedup=ChimeDedup(),
                    playback=pb,
                    call_line=CallLine(),
                )({"signal": "done"}, cast("WebSocket", _GoneWs())),
                timeout=5.0,
            )
        finally:
            consumer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await consumer

        assert played  # the chime reached playback despite the gone peer


class TestHealthReply:
    """The health handler replies through WireReply -- gone-peer-safe."""

    @pytest.fixture
    def _health_with_fixed_uptime(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> DaemonHealth:
        monkeypatch.setattr(
            "punt_vox.daemon.health.time", SimpleNamespace(monotonic=lambda: 0.0)
        )
        return DaemonHealth(PlaybackQueue(SystemPlaybackHost()), lambda: 0, 0)

    @pytest.mark.asyncio
    async def test_health_reports_through_wire_reply(self) -> None:
        """A health request returns an id-stamped health payload."""
        health = DaemonHealth(PlaybackQueue(SystemPlaybackHost()), lambda: 0, 0)
        ws = _CollectingWs()
        await HealthHandler(health=health)({"id": "h1"}, cast("WebSocket", ws))

        assert ws.sent[-1]["type"] == "health"
        assert ws.sent[-1]["id"] == "h1"

    @pytest.mark.asyncio
    async def test_unavailable_output_diagnostics_preserve_base_health(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        _health_with_fixed_uptime: DaemonHealth,
    ) -> None:
        async def unavailable(_probe: OutputHealth) -> None:
            return None

        monkeypatch.setattr(OutputHealth, "probe_within_budget", unavailable)
        health = _health_with_fixed_uptime
        ws = _CollectingWs()
        await HealthHandler(health=health, output_health=OutputHealth(tmp_path))(
            {"id": "h1", "output_dirs": True}, cast("WebSocket", ws)
        )

        assert ws.sent[-1] == {**health.full_payload(), "type": "health", "id": "h1"}

    @pytest.mark.asyncio
    async def test_output_probe_exception_preserves_base_health(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        _health_with_fixed_uptime: DaemonHealth,
    ) -> None:
        def broken_probe(_probe: OutputHealth) -> None:
            raise RuntimeError("output probe failed")

        monkeypatch.setattr(OutputHealth, "probe", broken_probe)
        health = _health_with_fixed_uptime
        ws = _CollectingWs()
        await HealthHandler(health=health, output_health=OutputHealth(tmp_path))(
            {"id": "h1", "output_dirs": True}, cast("WebSocket", ws)
        )

        assert ws.sent[-1] == {**health.full_payload(), "type": "health", "id": "h1"}

    @pytest.mark.asyncio
    async def test_gone_peer_during_health_send_does_not_raise(self) -> None:
        """A peer gone while health replies is absorbed instead of tearing down.

        Reaching the end of the call without an exception is the assertion.
        """
        health = DaemonHealth(PlaybackQueue(SystemPlaybackHost()), lambda: 0, 0)
        await HealthHandler(health=health)({"id": "h2"}, cast("WebSocket", _GoneWs()))


class TestVoicesHandler:
    """The voices handler rejects a malformed provider without tearing the socket."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("key", ["provider", "model"])
    async def test_non_string_field_is_a_rejected_op(
        self, caplog: pytest.LogCaptureFixture, key: str
    ) -> None:
        """A non-string field is a rejected client request, not a fault.

        The ValueError from the parse is caught and replied as an id-stamped error
        frame -- the parse must not escape the handler and tear the connection
        down -- and it audits at WARNING "rejected op", never ERROR "operation
        failed", because the client sent a bad request, not the daemon failing.
        """
        ws = _CollectingWs()
        msg: dict[str, object] = {"id": "v1", "provider": "openai", key: 123}
        with caplog.at_level(logging.WARNING, logger="punt_vox.daemon.wire_reply"):
            await VoicesHandler()(msg, cast("WebSocket", ws))

        assert ws.sent[-1]["type"] == "error"
        assert ws.sent[-1]["id"] == "v1"
        assert "must be a string" in str(ws.sent[-1]["message"])
        assert any("rejected op" in r.getMessage() for r in caplog.records)
        assert not any("operation failed" in r.getMessage() for r in caplog.records)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("model", "has_marin"),
        [
            (None, False),
            ("  ", False),
            ("tts-1-hd", False),
            (" gpt-4o-mini-tts ", True),
        ],
    )
    async def test_openai_roster_uses_wire_model(
        self, monkeypatch: pytest.MonkeyPatch, model: str | None, has_marin: bool
    ) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        ws = _CollectingWs()
        await VoicesHandler()(
            {"id": "v1", "provider": "openai", "model": model}, cast("WebSocket", ws)
        )
        assert ws.sent[-1]["type"] == "voices"
        roster = ws.sent[-1]["voices"]
        assert isinstance(roster, list)
        assert ("marin" in roster) == has_marin

    @pytest.mark.asyncio
    async def test_unknown_openai_model_is_rejected(self) -> None:
        ws = _CollectingWs()
        await VoicesHandler()(
            {"id": "v1", "provider": "openai", "model": "tts-2"},
            cast("WebSocket", ws),
        )
        assert ws.sent[-1]["type"] == "error"
        assert "tts-2" in str(ws.sent[-1]["message"])

    @pytest.mark.asyncio
    async def test_elevenlabs_roster_accepts_unlisted_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ELEVENLABS_API_KEY", "sk-test")
        monkeypatch.setattr(
            ElevenLabsProvider, "list_voices", MagicMock(return_value=["roger"])
        )
        ws = _CollectingWs()
        await VoicesHandler()(
            {"id": "v1", "provider": "elevenlabs", "model": "eleven_monolingual_v1"},
            cast("WebSocket", ws),
        )
        assert ws.sent[-1]["type"] == "voices"
        assert ws.sent[-1]["voices"] == ["roger"]

    @pytest.mark.asyncio
    async def test_operational_failure_is_a_fault_not_a_rejection(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An OSError resolving the provider is a server fault, not a rejected op.

        A provider that cannot be resolved or listed (an I/O or lookup fault) is a
        server-side failure, so the reply routes through WireReply.fault -- an
        id-stamped clean error frame the client can read, audited at ERROR
        "operation failed", never WARNING "rejected op" (which would blame the
        client). Reaching the assertions without a raise is the connection-intact
        check.
        """

        def boom(*_args: object, **_kwargs: object) -> object:
            raise OSError("voice service unreachable")

        monkeypatch.setattr("punt_vox.daemon.system_handlers.get_provider", boom)
        ws = _CollectingWs()
        with caplog.at_level(logging.WARNING, logger="punt_vox.daemon.wire_reply"):
            await VoicesHandler()(
                {"id": "v2", "provider": "polly"}, cast("WebSocket", ws)
            )

        assert ws.sent[-1]["type"] == "error"
        assert ws.sent[-1]["id"] == "v2"
        # VoicesHandler catches the OSError in its own (ValueError, LookupError,
        # OSError) clause and replies via reject_or_fault -> WireReply.fault as a
        # SafeFault; it never escapes to the router's broad-except. The OSError has
        # no in-jail filename, so the wire carries the generic verdict while the
        # raw "voice service unreachable" stays in the log.
        assert ws.sent[-1]["message"] == "operation failed"
        assert any(
            r.levelno == logging.ERROR and "operation failed" in r.getMessage()
            for r in caplog.records
        )
        assert not any("rejected op" in r.getMessage() for r in caplog.records)

    @pytest.mark.asyncio
    async def test_unexpected_provider_exception_is_a_fault_not_a_teardown(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A provider exception outside the trio is caught, faulted, and logged.

        A vendor SDK can raise outside ValueError/LookupError/OSError (boto3's
        ClientError, an ElevenLabs client error). The router awaits this handler
        with no guard of its own, so the broad boundary catch must convert the
        escape into an id-stamped fault frame -- connection intact -- and log the
        traceback, never let it propagate and tear the shared socket down.
        Reaching the assertions without a raise is the connection-intact check.
        The wire message stays generic; the vendor detail lives in the log only.
        """

        def boom(*_args: object, **_kwargs: object) -> object:
            raise RuntimeError("unexpected vendor failure")

        monkeypatch.setattr("punt_vox.daemon.system_handlers.get_provider", boom)
        ws = _CollectingWs()
        with caplog.at_level(logging.ERROR, logger="punt_vox.daemon"):
            await VoicesHandler()(
                {"id": "v3", "provider": "polly"}, cast("WebSocket", ws)
            )

        assert ws.sent[-1]["type"] == "error"
        assert ws.sent[-1]["id"] == "v3"
        # Generic on the wire -- the RuntimeError text never leaks to the client.
        assert ws.sent[-1]["message"] == "operation failed"
        # The full traceback is logged for the audit trail (logger.exception),
        # and the cause is never silently lost -- the exception detail is attached.
        assert any(
            r.levelno == logging.ERROR
            and r.name == "punt_vox.daemon.system_handlers"
            and r.exc_info is not None
            and "unexpected vendor failure" in str(r.exc_info[1])
            for r in caplog.records
        )
        # ...and it audits as an operational fault, never a client rejection.
        assert not any("rejected op" in r.getMessage() for r in caplog.records)

    @pytest.mark.asyncio
    async def test_gone_peer_during_send_does_not_raise(self) -> None:
        """A peer gone while the handler replies is absorbed by WireReply.

        The reply routes through WireReply's disconnect-safe send, so a socket
        that raises WebSocketDisconnect mid-reply yields a clean no-op instead of
        a traceback escaping the handler (which would tear the connection down).
        Reaching the end of the call without an exception is the assertion.
        """

        class _GoneWs:
            async def send_json(self, _payload: dict[str, object]) -> None:
                raise WebSocketDisconnect(code=1006)

        # A non-string provider drives the error reply; the gone peer must not
        # turn that reply into a raise escaping the handler.
        await VoicesHandler()(
            {"id": "v1", "provider": 123}, cast("WebSocket", _GoneWs())
        )

    @pytest.mark.asyncio
    async def test_missing_provider_field_is_a_rejected_op(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A wire message with no ``provider`` field is a rejected client op.

        State is the sole authority on which provider voxd runs (design
        §3.7); the parse for ``provider`` is ``WireMessage.required_str`` and
        a missing field must not fall through to a daemon guess. The
        rejection audits as WARNING "rejected op", not ERROR "operation
        failed" -- the client sent an incomplete request, and the
        message names the missing field.
        """
        ws = _CollectingWs()
        with caplog.at_level(logging.WARNING, logger="punt_vox.daemon.wire_reply"):
            await VoicesHandler()({"id": "v0"}, cast("WebSocket", ws))

        assert ws.sent[-1]["type"] == "error"
        assert ws.sent[-1]["id"] == "v0"
        assert "provider" in str(ws.sent[-1]["message"])
        assert any("rejected op" in r.getMessage() for r in caplog.records)

    @pytest.mark.asyncio
    async def test_uncredentialed_provider_crosses_verbatim_via_error(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The F2 wire promise on the voices op.

        When ``get_provider`` raises :class:`ProviderUnavailableError`
        (the daemon has no credentials for a known provider), the
        message must reach the client verbatim through
        ``WireReply.error`` -- NOT through fault() and NOT laundered
        to "operation failed". Same shape ``mic:unmute`` gets for the
        same underlying condition, so ``mic:voice`` and ``mic:unmute``
        return one text for one fact.

        This test catches the defect where the type
        was defined and caught but never raised: driving a real
        ``ProviderUnavailableError`` through the handler ensures the
        end-to-end path works, not just its pieces.
        """
        from _unmet_credential import Unmet

        from punt_vox.core.types.provider_errors import ProviderUnavailableError

        detail = (
            "provider 'polly' is configured but voxd has no AWS credentials "
            "(AWS_PROFILE, or AWS_ACCESS_KEY_ID + AWS_SECRET_ACCESS_KEY); "
            "run `vox doctor`"
        )

        def boom(*_args: object, **_kwargs: object) -> object:
            raise ProviderUnavailableError.missing("polly", Unmet(detail))

        monkeypatch.setattr("punt_vox.daemon.system_handlers.get_provider", boom)
        ws = _CollectingWs()
        with caplog.at_level(logging.WARNING, logger="punt_vox.daemon.wire_reply"):
            await VoicesHandler()(
                {"id": "vf2", "provider": "polly"}, cast("WebSocket", ws)
            )

        assert ws.sent[-1]["type"] == "error"
        assert ws.sent[-1]["id"] == "vf2"
        assert ws.sent[-1]["message"] == detail
        # Never through fault() / "operation failed" for this class.
        assert not any("operation failed" in r.getMessage() for r in caplog.records)
        assert any("rejected op" in r.getMessage() for r in caplog.records)

    @pytest.mark.asyncio
    async def test_unknown_provider_crosses_verbatim_via_error(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """F4 on the voices op: hand-edited ``provider: ploly``.

        ``UnknownProviderError`` is a ``ValueError`` subclass, so
        ``system_handlers.VoicesHandler`` catches it in the existing
        ``(ValueError, LookupError, OSError)`` trio and routes it
        through ``reject_or_fault`` -> ``WireReply.error``. The
        message crosses verbatim, and the audit line is a WARNING
        rejected op rather than an ERROR operation failed.
        """
        from punt_vox.core.types.provider_errors import UnknownProviderError

        def boom(*_args: object, **_kwargs: object) -> object:
            raise UnknownProviderError.unknown(
                "ploly", ["elevenlabs", "openai", "polly"]
            )

        monkeypatch.setattr("punt_vox.daemon.system_handlers.get_provider", boom)
        ws = _CollectingWs()
        with caplog.at_level(logging.WARNING, logger="punt_vox.daemon.wire_reply"):
            await VoicesHandler()(
                {"id": "vf4", "provider": "ploly"}, cast("WebSocket", ws)
            )

        assert ws.sent[-1]["type"] == "error"
        assert ws.sent[-1]["id"] == "vf4"
        assert ws.sent[-1]["message"] == (
            "Unknown provider 'ploly'. Available: elevenlabs, openai, polly"
        )
        assert not any("operation failed" in r.getMessage() for r in caplog.records)
        assert any("rejected op" in r.getMessage() for r in caplog.records)

    @pytest.mark.asyncio
    async def test_voice_not_found_crosses_verbatim_via_error(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """F5 on the voices op: an unknown-voice error crosses verbatim.

        The originally reported incident was ``bella`` (an
        ElevenLabs voice) reaching the OpenAI provider and coming back
        as "operation failed". The synthesize path catches this
        explicitly; ``VoicesHandler`` catches it via the ValueError
        branch of ``reject_or_fault``. Either way the sentence must
        cross the wire.
        """
        from punt_vox.core.types.errors import VoiceNotFoundError

        def list_voices() -> list[str]:
            raise VoiceNotFoundError("bella", ["alloy", "ash", "ballad"])

        provider = type(
            "_StubProvider", (), {"list_voices": staticmethod(list_voices)}
        )()

        def factory(*_args: object, **_kwargs: object) -> object:
            return provider

        monkeypatch.setattr("punt_vox.daemon.system_handlers.get_provider", factory)
        ws = _CollectingWs()
        with caplog.at_level(logging.WARNING, logger="punt_vox.daemon.wire_reply"):
            await VoicesHandler()(
                {"id": "vf5", "provider": "openai"}, cast("WebSocket", ws)
            )

        assert ws.sent[-1]["type"] == "error"
        assert ws.sent[-1]["id"] == "vf5"
        assert (
            ws.sent[-1]["message"]
            == "Unknown voice 'bella'. Available: ['alloy', 'ash', 'ballad']"
        )
        assert not any("operation failed" in r.getMessage() for r in caplog.records)

    @pytest.mark.asyncio
    async def test_a_rejected_provider_key_crosses_as_a_concise_reason(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A 401 on the roster fetch reaches the client as its reason.

        The roster fetch is the panel's first call, so it meets a bad key first;
        the client must read the refusal and its code, not ``"operation failed"``.
        """
        client = MagicMock()
        client.voices.get_all.side_effect = ApiError(
            status_code=401,
            headers={"content-type": "application/json", "server": "envoy"},
            body={
                "detail": {"status": "invalid_api_key", "message": "Invalid API key"}
            },
        )
        provider = ElevenLabsProvider(client=client)

        def factory(*_args: object, **_kwargs: object) -> object:
            return provider

        monkeypatch.setattr("punt_vox.daemon.system_handlers.get_provider", factory)
        ws = _CollectingWs()
        with caplog.at_level(logging.WARNING, logger="punt_vox.daemon"):
            await VoicesHandler()(
                {"id": "v401", "provider": "elevenlabs"}, cast("WebSocket", ws)
            )

        assert ws.sent[-1]["type"] == "error"
        assert ws.sent[-1]["message"] == (
            "provider 'elevenlabs' refused the request "
            "(HTTP 401: invalid_api_key); run `vox doctor`"
        )
        assert not any("operation failed" in r.getMessage() for r in caplog.records)
