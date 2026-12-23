"""Tests for punt_vox.daemon.synthesis -- SynthesisPipeline and helpers."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import replace
from pathlib import Path
from typing import Self, cast, final
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from _speech_defaults import use_fake_selector
from conftest import _get_valid_mp3_bytes  # pyright: ignore[reportPrivateUsage]

from punt_vox.core.types.provider_protocols import AudioRequest, TTSProvider
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_tuning import VoiceTuning
from punt_vox.daemon.api_key_env import ApiKeyEnv
from punt_vox.daemon.call_line import CallLine
from punt_vox.daemon.direct_play import DirectPlayInvocation
from punt_vox.daemon.outcome_discard import OutcomeDiscard
from punt_vox.daemon.output_discard import OutputDiscard
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.playback_result import PlaybackResult
from punt_vox.daemon.providers.openai import OpenAIProvider
from punt_vox.daemon.speech.normalize import SpeechText
from punt_vox.daemon.speech_preparation import SpeechPreparation
from punt_vox.daemon.synthesis import SynthesisPipeline
from punt_vox.daemon.synthesis_backend import SynthesisBackend
from punt_vox.daemon.synthesis_cache import SynthesisCache
from punt_vox.daemon.synthesis_result import SynthesisOutcome
from punt_vox.daemon.system_playback_host import SystemPlaybackHost

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "limit", "tags", "vibe_prefix", "inline_prefix"),
    [
        ("eleven_v3", 5_000, "[whispers]", "[whispers] ", "[sighs] "),
        ("eleven_v3", 5_000, None, "", "[sighs] "),
        ("eleven_multilingual_v2", 10_000, "[whispers]", "", ""),
    ],
    ids=["v3-session", "v3-inline", "non-expressive"],
)
async def test_session_vibe_at_elevenlabs_chunk_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mock_elevenlabs_client: MagicMock,
    model: str,
    limit: int,
    tags: str | None,
    vibe_prefix: str,
    inline_prefix: str,
) -> None:
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-elevenlabs")
    monkeypatch.setattr("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path / "cache")
    sentence = "The last train is waiting."
    body = " ".join([sentence] * 410)
    with patch(
        "punt_vox.daemon.providers.elevenlabs_client.ElevenLabs",
        return_value=mock_elevenlabs_client,
    ):
        outcome = await _make_pipeline().synthesize_to_file(
            f"[sighs] {body}",
            SynthesisSpec(provider="elevenlabs", model=model, vibe_tags=tags),
        )
    outcome.path.unlink()
    chunks: list[str] = [
        call.kwargs["text"]
        for call in mock_elevenlabs_client.text_to_speech.stream.call_args_list
    ]
    assert len(chunks) > 1
    assert all(0 < len(chunk) <= limit for chunk in chunks)
    if vibe_prefix:
        assert [chunk.startswith(vibe_prefix) for chunk in chunks] == [True] * len(
            chunks
        )
    assert " ".join(chunk.removeprefix(vibe_prefix) for chunk in chunks) == (
        inline_prefix + body
    )


@pytest.mark.asyncio
async def test_session_vibe_does_not_reuse_literal_or_legacy_audio(
    tmp_path: Path, mock_elevenlabs_client: MagicMock
) -> None:
    pipeline = _make_pipeline()
    spec = SynthesisSpec(provider="elevenlabs", model="eleven_v3")
    with (
        patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path),
        patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-elevenlabs"}),
        patch(
            "punt_vox.daemon.providers.elevenlabs_client.ElevenLabs",
            return_value=mock_elevenlabs_client,
        ),
    ):
        old_take = await pipeline.synthesize_to_file("[whispers] Come closer.", spec)
        assert not old_take.cached
        old_take.path.unlink()
        vibed_spec = replace(spec, vibe_tags=" [whispers] ")
        new_take = await pipeline.synthesize_to_file("Come closer.", vibed_spec)
        assert not new_take.cached
        new_take.path.unlink()
        repeat = await pipeline.synthesize_to_file("Come closer.", vibed_spec)
        assert repeat.cached
        repeat.path.unlink()
    calls = mock_elevenlabs_client.text_to_speech.stream.call_args_list
    assert [call.kwargs["text"] for call in calls] == ["[whispers] Come closer."] * 2


@pytest.mark.asyncio
async def test_session_vibe_does_not_replay_pre_upgrade_cache_entry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mock_elevenlabs_client: MagicMock,
) -> None:
    prefix = "[whispers] "
    body = " ".join(["The last train is waiting."] * 210)
    legacy_payload = json.dumps(
        {
            "version": 3,
            "text": prefix + body,
            "voice": "",
            "provider": "elevenlabs",
            "model": "eleven_v3",
            "rate": None,
            "language": None,
            "stability": None,
            "similarity": None,
            "style": None,
            "speaker_boost": None,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    legacy_digest = hashlib.md5(legacy_payload, usedforsecurity=False).hexdigest()
    (tmp_path / f"{legacy_digest}.mp3").write_bytes(_get_valid_mp3_bytes())
    monkeypatch.setattr("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-elevenlabs")
    spec = SynthesisSpec(
        provider="elevenlabs", model="eleven_v3", vibe_tags=prefix.strip()
    )
    with patch(
        "punt_vox.daemon.providers.elevenlabs_client.ElevenLabs",
        return_value=mock_elevenlabs_client,
    ):
        outcome = await _make_pipeline().synthesize_to_file(body, spec)
    outcome.path.unlink()

    assert not outcome.cached
    chunks = mock_elevenlabs_client.text_to_speech.stream.call_args_list
    assert len(chunks) > 1
    assert all(call.kwargs["text"].startswith(prefix) for call in chunks)


@pytest.mark.parametrize(
    "changed",
    [
        SynthesisSpec(rate=150),
        SynthesisSpec(model="other-model"),
        SynthesisSpec(language="de"),
        SynthesisSpec(tuning=VoiceTuning(stability=0.2)),
        SynthesisSpec(tuning=VoiceTuning(similarity=0.3)),
        SynthesisSpec(tuning=VoiceTuning(style=0.4)),
        SynthesisSpec(tuning=VoiceTuning(speaker_boost=False)),
    ],
    ids=["rate", "model", "language", "stability", "similarity", "style", "boost"],
)
def test_cache_isolates_synthesis_settings(
    tmp_path: Path, changed: SynthesisSpec
) -> None:
    async def drive() -> None:
        pipeline = SynthesisPipeline(
            backend=SynthesisBackend(),
            discards=OutputDiscard,
            playback_mutex=asyncio.Lock(),
        )
        source = tmp_path / "synthesized.mp3"
        source.write_bytes(b"rate=90")
        with (
            patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path / "cache"),
            patch("punt_vox.daemon.synthesis_backend.get_provider"),
            patch(
                "punt_vox.daemon.synthesis.TempFileSynthesis.run",
                new_callable=AsyncMock,
                return_value=source,
            ) as synthesize,
        ):
            baseline = SynthesisSpec(rate=90)
            first = await pipeline.synthesize_to_file("hello", baseline)
            assert not first.cached
            again = await pipeline.synthesize_to_file("hello", baseline)
            assert again.cached
            source.write_bytes(b"changed settings")
            result = await pipeline.synthesize_to_file(
                "hello", replace(changed, rate=changed.rate or 90)
            )
            logger.info(
                "changed=%r cached=%s bytes=%r",
                changed,
                result.cached,
                result.path.read_bytes(),
            )
            assert not result.cached
            assert result.path.read_bytes() == b"changed settings"
            assert synthesize.await_count == 2

    asyncio.run(drive())


def _default_spec(**overrides: object) -> SynthesisSpec:
    """Build a SynthesisSpec with sensible test defaults."""
    defaults: dict[str, object] = {
        "voice": None,
        "provider": "espeak",
        "model": None,
        "language": None,
        "rate": None,
        "vibe_tags": None,
        "tuning": VoiceTuning(),
        "api_key": None,
    }
    defaults.update(overrides)
    return SynthesisSpec(**defaults)  # type: ignore[arg-type]


def _make_pipeline() -> SynthesisPipeline:
    """Build a SynthesisPipeline with a fresh PlaybackQueue mutex."""
    return SynthesisPipeline(
        backend=SynthesisBackend(),
        discards=OutputDiscard,
        playback_mutex=PlaybackQueue(SystemPlaybackHost()).mutex,
    )


def _record_result(results: list[dict[str, object]]) -> Callable[..., None]:
    """Return a record_result callback that appends to results."""

    def _record(result: PlaybackResult) -> None:
        results.append(
            {
                "file": str(result.path),
                "rc": result.rc,
                "elapsed_s": result.elapsed_s,
                "stderr": result.stderr,
                "ts": result.ts,
            }
        )

    return _record


class TestTryDirectPlay:
    """Voxd dispatches to provider.play_directly for local providers."""

    def _run(
        self,
        provider: MagicMock,
        pipeline: SynthesisPipeline,
        results: list[dict[str, object]],
    ) -> int | Exception | None:
        with patch(
            "punt_vox.daemon.synthesis_backend.get_provider", return_value=provider
        ):
            return asyncio.run(
                pipeline.try_direct_play(
                    "hello",
                    _default_spec(),
                    admission=CallLine().admit(),
                    record_result=_record_result(results),
                )
            )

    def test_returns_provider_rc_on_success(self) -> None:
        pipeline = _make_pipeline()
        results: list[dict[str, object]] = []
        provider = MagicMock()
        provider.play_directly = MagicMock(return_value=0)

        rc = self._run(provider, pipeline, results)

        assert rc == 0
        assert len(results) == 1
        assert results[0]["rc"] == 0
        provider.play_directly.assert_called_once()

    def test_returns_none_for_cloud_provider(self) -> None:
        """A provider lacking play_directly opts out of the direct-play path."""
        pipeline = _make_pipeline()
        results: list[dict[str, object]] = []
        provider = MagicMock(spec=["name", "synthesize"])

        rc = self._run(provider, pipeline, results)

        assert rc is None
        assert len(results) == 0

    def test_nonzero_rc_logs_error(self, caplog: pytest.LogCaptureFixture) -> None:
        pipeline = _make_pipeline()
        results: list[dict[str, object]] = []
        provider = MagicMock()
        provider.play_directly = MagicMock(return_value=2)

        with caplog.at_level(logging.ERROR, logger="punt_vox.daemon"):
            rc = self._run(provider, pipeline, results)

        assert rc == 2
        assert "Direct-play FAILED" in caplog.text
        assert len(results) == 1
        assert results[0]["rc"] == 2

    def test_get_provider_exception_returned(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Provider construction failure surfaces as an Exception, not a crash."""
        pipeline = _make_pipeline()
        results: list[dict[str, object]] = []

        with (
            caplog.at_level(logging.ERROR, logger="punt_vox.daemon"),
            patch(
                "punt_vox.daemon.synthesis_backend.get_provider",
                side_effect=ValueError("unknown provider"),
            ),
        ):
            result = asyncio.run(
                pipeline.try_direct_play(
                    "hello",
                    _default_spec(),
                    admission=CallLine().admit(),
                    record_result=_record_result(results),
                )
            )

        assert isinstance(result, ValueError)
        assert "unknown provider" in str(result)
        assert "Direct-play raised" in caplog.text
        [record] = [
            r
            for r in caplog.records
            if r.name == "punt_vox.daemon.synthesis" and r.levelno >= logging.ERROR
        ]
        assert record.exc_info is not None
        assert isinstance(record.exc_info[1], ValueError)

    def test_unexpected_failure_log_omits_raw_provider(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Even unexpected faults must not echo the caller's provider field."""
        pipeline = _make_pipeline()
        results: list[dict[str, object]] = []
        spec = _default_spec(provider="espeak\nFATAL forged entry")

        with (
            caplog.at_level(logging.ERROR, logger="punt_vox.daemon"),
            patch(
                "punt_vox.daemon.synthesis_backend.get_provider",
                side_effect=ValueError("boom"),
            ),
        ):
            asyncio.run(
                pipeline.try_direct_play(
                    "hello",
                    spec,
                    admission=CallLine().admit(),
                    record_result=_record_result(results),
                )
            )

        raised = [r for r in caplog.records if "Direct-play raised" in r.getMessage()]
        assert len(raised) == 1
        message = raised[0].getMessage()
        assert "forged entry" not in caplog.text
        assert "\n" not in message
        assert message.splitlines() == [message]  # exactly one physical line

    def test_no_api_key_skips_env_lock(self) -> None:
        """Local providers without an API key must not block on _env_lock."""
        pipeline = _make_pipeline()
        results: list[dict[str, object]] = []
        provider = MagicMock()
        provider.play_directly = MagicMock(return_value=0)

        sentinel_lock = MagicMock(wraps=asyncio.Lock())
        sentinel_lock.__aenter__ = AsyncMock()
        sentinel_lock.__aexit__ = AsyncMock(return_value=None)

        with patch(
            "punt_vox.daemon.synthesis_backend.get_provider", return_value=provider
        ):
            old_lock = pipeline._env_lock
            pipeline._env_lock = sentinel_lock
            try:
                asyncio.run(
                    pipeline.try_direct_play(
                        "hello",
                        _default_spec(),
                        admission=CallLine().admit(),
                        record_result=_record_result(results),
                    )
                )
            finally:
                pipeline._env_lock = old_lock

        sentinel_lock.__aenter__.assert_not_called()

    def test_api_key_acquires_env_lock_for_cloud_provider(self) -> None:
        """API-key path must serialize via _env_lock to protect os.environ."""
        pipeline = _make_pipeline()
        results: list[dict[str, object]] = []
        provider = MagicMock()
        provider.play_directly = MagicMock(return_value=0)

        sentinel_lock = MagicMock()
        sentinel_lock.__aenter__ = AsyncMock()
        sentinel_lock.__aexit__ = AsyncMock(return_value=None)

        with patch(
            "punt_vox.daemon.synthesis_backend.get_provider", return_value=provider
        ):
            old_lock = pipeline._env_lock
            pipeline._env_lock = sentinel_lock
            try:
                asyncio.run(
                    pipeline.try_direct_play(
                        "hello",
                        _default_spec(provider="elevenlabs", api_key="secret"),
                        admission=CallLine().admit(),
                        record_result=_record_result(results),
                    )
                )
            finally:
                pipeline._env_lock = old_lock

        sentinel_lock.__aenter__.assert_called_once()


class TestDirectPlayProtocol:
    """Direct-play capability is detected via the DirectPlayProvider protocol."""

    def test_polly_is_not_direct_play(self) -> None:
        from punt_vox.core.types.direct_play import DirectPlayProvider
        from punt_vox.daemon.providers.polly import PollyProvider

        with patch("punt_vox.daemon.providers.polly.boto3.client"):
            provider = PollyProvider()
        assert not isinstance(provider, DirectPlayProvider)

    def test_openai_is_not_direct_play(self) -> None:
        from punt_vox.core.types.direct_play import DirectPlayProvider
        from punt_vox.daemon.providers.openai import OpenAIProvider

        with patch.dict("os.environ", {"OPENAI_API_KEY": "sk-test"}):
            provider = OpenAIProvider()
        assert not isinstance(provider, DirectPlayProvider)

    def test_elevenlabs_is_not_direct_play(self) -> None:
        from punt_vox.core.types.direct_play import DirectPlayProvider
        from punt_vox.daemon.providers.elevenlabs import ElevenLabsProvider

        with patch.dict("os.environ", {"ELEVENLABS_API_KEY": "test"}):
            provider = ElevenLabsProvider()
        assert not isinstance(provider, DirectPlayProvider)

    def test_espeak_provider_is_not_direct_play(self) -> None:
        """EspeakProvider is not a DirectPlayProvider."""
        from punt_vox.core.types.direct_play import DirectPlayProvider
        from punt_vox.daemon.providers.espeak import EspeakProvider

        with patch(
            "punt_vox.daemon.providers.espeak._find_espeak_binary",
            return_value="/usr/bin/espeak-ng",
        ):
            provider = EspeakProvider()
        assert not isinstance(provider, DirectPlayProvider)

    def test_espeak_provider_hands_out_its_direct_player(self) -> None:
        from punt_vox.core.types.direct_play import DirectPlayProvider, DirectPlaySource
        from punt_vox.daemon.providers.espeak import EspeakProvider
        from punt_vox.daemon.providers.local_play import EspeakDirectPlayer

        with patch(
            "punt_vox.daemon.providers.espeak._find_espeak_binary",
            return_value="/usr/bin/espeak-ng",
        ):
            provider = EspeakProvider()
        assert isinstance(provider, DirectPlaySource)
        player = provider.direct_player()
        assert isinstance(player, EspeakDirectPlayer)
        assert isinstance(player, DirectPlayProvider)

    def test_say_provider_hands_out_its_direct_player(self) -> None:
        from punt_vox.core.types.direct_play import DirectPlayProvider, DirectPlaySource
        from punt_vox.daemon.providers.local_play import SayDirectPlayer
        from punt_vox.daemon.providers.say import SayProvider

        with (
            patch("punt_vox.daemon.providers.say.platform") as mock_platform,
            patch("punt_vox.daemon.providers.say.shutil") as mock_shutil,
        ):
            mock_platform.system.return_value = "Darwin"
            mock_shutil.which.return_value = "/usr/bin/say"
            provider = SayProvider()
        assert isinstance(provider, DirectPlaySource)
        player = provider.direct_player()
        assert isinstance(player, SayDirectPlayer)
        assert isinstance(player, DirectPlayProvider)

    def test_cloud_provider_is_not_a_direct_play_source(self) -> None:
        from punt_vox.core.types.direct_play import DirectPlaySource

        with patch.dict("os.environ", {"OPENAI_API_KEY": "sk-test"}):
            provider = OpenAIProvider()
        assert not isinstance(provider, DirectPlaySource)

    def test_invocation_plays_through_the_sources_player(self) -> None:
        request = AudioRequest(text="hello")
        played: list[AudioRequest] = []

        class Player:
            def play_directly(self, request: AudioRequest) -> int:
                played.append(request)
                return 7

        class Source:
            def direct_player(self) -> Player:
                return Player()

        invocation = DirectPlayInvocation(
            ApiKeyEnv("espeak", None),
            cast("Callable[[], TTSProvider]", Source),
            request,
        )
        assert invocation.run() == 7
        assert played == [request]

    def test_invocation_opts_out_for_a_file_only_provider(self) -> None:
        class FileOnly:
            def synthesize(self) -> None:
                raise AssertionError("direct play must not synthesize")

        invocation = DirectPlayInvocation(
            ApiKeyEnv("polly", None),
            cast("Callable[[], TTSProvider]", FileOnly),
            AudioRequest(text="hi"),
        )
        assert invocation.run() is None


class TestDirectPlaySerialization:
    """Direct-play and queued playback share _playback_mutex."""

    def test_concurrent_direct_plays_serialize(self) -> None:
        """Two concurrent direct-play calls must not run in parallel."""
        import time as time_module

        pipeline = _make_pipeline()
        results: list[dict[str, object]] = []

        starts: list[float] = []
        ends: list[float] = []

        def slow_play(_request: object) -> int:
            starts.append(time_module.monotonic())
            time_module.sleep(0.1)
            ends.append(time_module.monotonic())
            return 0

        provider = MagicMock()
        provider.play_directly = slow_play

        async def _drive() -> None:
            with patch(
                "punt_vox.daemon.synthesis_backend.get_provider", return_value=provider
            ):
                await asyncio.gather(
                    pipeline.try_direct_play(
                        "one",
                        _default_spec(),
                        admission=CallLine().admit(),
                        record_result=_record_result(results),
                    ),
                    pipeline.try_direct_play(
                        "two",
                        _default_spec(),
                        admission=CallLine().admit(),
                        record_result=_record_result(results),
                    ),
                )

        asyncio.run(_drive())

        assert len(starts) == 2
        assert len(ends) == 2
        first_end = min(ends)
        second_start = max(starts)
        assert second_start >= first_end, (
            f"direct-play calls overlapped: "
            f"second_start={second_start}, first_end={first_end}"
        )


class TestApiKeyPassthroughIntegration:
    """End-to-end api_key flow: WebSocket -> _handle_record -> provider."""

    def _build_stub_provider(self, observed: list[str | None]) -> type:
        """Return a stub TTSProvider class that records the observed api key."""
        from punt_vox.core.types.provider_protocols import (
            AudioProviderId,
            AudioResult,
            HealthCheck,
        )

        valid_mp3 = _get_valid_mp3_bytes()

        class _StubProvider:
            name = "elevenlabs"
            default_voice = "matilda"
            supports_expressive_tags = False

            def __init__(self) -> None:
                observed.append(os.environ.get("ELEVENLABS_API_KEY"))

            def synthesize(
                self, request: AudioRequest, output_path: Path
            ) -> AudioResult:
                output_path.write_bytes(valid_mp3)
                return AudioResult(
                    path=output_path,
                    text=request.text,
                    provider=AudioProviderId.elevenlabs,
                    voice="matilda",
                )

            def generate_audio(self, request: AudioRequest) -> AudioResult:
                raise NotImplementedError

            def resolve_voice(self, name: str, language: str | None = None) -> str:
                return name or "matilda"

            def get_default_voice(self, language: str) -> str:
                return "matilda"

            def list_voices(self, language: str | None = None) -> list[str]:
                return ["matilda"]

            def infer_language_from_voice(self, voice: str) -> str | None:
                return None

            def check_health(self) -> list[HealthCheck]:
                return []

        return _StubProvider

    @pytest.fixture(autouse=True)
    def _fake_selector(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        use_fake_selector(monkeypatch, tmp_path)

    def _run_record(
        self,
        api_key: str | None,
        observed: list[str | None],
        monkeypatch: pytest.MonkeyPatch,
    ) -> dict[str, object]:
        """Send a record message over a real WebSocket and return the response."""
        from starlette.testclient import TestClient

        from punt_vox.daemon.bare_app import DaemonApp

        stub_provider_cls = self._build_stub_provider(observed)

        def fake_get_provider(
            name: str,
            *,
            config_dir: object = None,
            model: str | None = None,
        ) -> object:
            assert name == "elevenlabs"
            return stub_provider_cls()

        monkeypatch.setattr(
            "punt_vox.daemon.synthesis_backend.get_provider", fake_get_provider
        )

        # Disable the cache so every call reaches the stub factory.
        from punt_vox.daemon.quip_cache import CacheKey as _CacheKey

        def _cache_miss(_key: _CacheKey) -> Path | None:
            return None

        def _cache_noop(_key: _CacheKey, _path: Path) -> None:
            return None

        monkeypatch.setattr("punt_vox.daemon.quip_cache.CacheKey.lookup", _cache_miss)
        monkeypatch.setattr("punt_vox.daemon.quip_cache.CacheKey.store", _cache_noop)

        app = DaemonApp().app()

        with tempfile.TemporaryDirectory() as out_dir:
            msg: dict[str, object] = {
                "type": "record",
                "id": "test-rec",
                "text": "billable synthesis",
                "provider": "elevenlabs",
                "voice": "matilda",
                "output_dir": out_dir,
            }
            if api_key is not None:
                msg["api_key"] = api_key

            with (
                TestClient(app) as client,
                client.websocket_connect("/ws") as ws,
            ):
                ws.send_json(msg)
                # The daemon acks with 'recording' before the terminal 'audio'.
                response: dict[str, object] = ws.receive_json()
                while response.get("type") == "recording":
                    response = ws.receive_json()

        return response

    def test_first_call_key_reaches_provider(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
        observed: list[str | None] = []

        response = self._run_record("test-key-alpha-billing", observed, monkeypatch)

        assert response.get("type") == "audio"
        assert len(observed) == 1
        assert observed[0] == "test-key-alpha-billing"

    def test_second_call_key_does_not_leak_from_first(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
        observed: list[str | None] = []

        self._run_record("test-key-alpha-billing", observed, monkeypatch)
        self._run_record("test-key-bravo-billing", observed, monkeypatch)

        assert observed == [
            "test-key-alpha-billing",
            "test-key-bravo-billing",
        ]
        assert os.environ.get("ELEVENLABS_API_KEY") is None

    def test_no_api_key_falls_back_to_ambient_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ELEVENLABS_API_KEY", "ambient-fallback-key")
        observed: list[str | None] = []

        self._run_record(None, observed, monkeypatch)

        assert len(observed) == 1
        assert observed[0] == "ambient-fallback-key"
        assert os.environ.get("ELEVENLABS_API_KEY") == "ambient-fallback-key"

    def test_previously_set_ambient_key_restored_after_per_call_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ELEVENLABS_API_KEY", "ambient-persistent-key")
        observed: list[str | None] = []

        self._run_record("per-call-override", observed, monkeypatch)

        assert observed == ["per-call-override"]
        assert os.environ.get("ELEVENLABS_API_KEY") == "ambient-persistent-key"


class TestCacheApiKeyBypass:
    """Cache bypass when ``api_key`` is set ensures billing isolation."""

    def _build_counting_provider(self, calls: list[str | None]) -> type:
        """Stub provider that appends to ``calls`` on every construction."""
        from punt_vox.core.types.provider_protocols import (
            AudioProviderId,
            AudioResult,
            HealthCheck,
        )

        valid_mp3 = _get_valid_mp3_bytes()

        class _CountingProvider:
            name = "elevenlabs"
            default_voice = "matilda"
            supports_expressive_tags = False

            def __init__(self) -> None:
                calls.append(os.environ.get("ELEVENLABS_API_KEY"))

            def synthesize(
                self, request: AudioRequest, output_path: Path
            ) -> AudioResult:
                output_path.write_bytes(valid_mp3)
                return AudioResult(
                    path=output_path,
                    text=request.text,
                    provider=AudioProviderId.elevenlabs,
                    voice="matilda",
                )

            def generate_audio(self, request: AudioRequest) -> AudioResult:
                raise NotImplementedError

            def resolve_voice(self, name: str, language: str | None = None) -> str:
                return name or "matilda"

            def get_default_voice(self, language: str) -> str:
                return "matilda"

            def list_voices(self, language: str | None = None) -> list[str]:
                return ["matilda"]

            def infer_language_from_voice(self, voice: str) -> str | None:
                return None

            def check_health(self) -> list[HealthCheck]:
                return []

        return _CountingProvider

    @pytest.fixture(autouse=True)
    def _fake_selector(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        use_fake_selector(monkeypatch, tmp_path)

    def _run_record(
        self,
        *,
        api_key: str | None,
        text: str,
        calls: list[str | None],
        monkeypatch: pytest.MonkeyPatch,
    ) -> dict[str, object]:
        """Send a ``record`` message over a real WebSocket."""
        from starlette.testclient import TestClient

        from punt_vox.daemon.bare_app import DaemonApp

        provider_cls = self._build_counting_provider(calls)

        def fake_get_provider(
            name: str,
            *,
            config_dir: object = None,
            model: str | None = None,
        ) -> object:
            assert name == "elevenlabs"
            return provider_cls()

        monkeypatch.setattr(
            "punt_vox.daemon.synthesis_backend.get_provider", fake_get_provider
        )

        app = DaemonApp().app()

        with tempfile.TemporaryDirectory() as out_dir:
            msg: dict[str, object] = {
                "type": "record",
                "id": "test-rec",
                "text": text,
                "provider": "elevenlabs",
                "voice": "matilda",
                "output_dir": out_dir,
            }
            if api_key is not None:
                msg["api_key"] = api_key

            with (
                TestClient(app) as client,
                client.websocket_connect("/ws") as ws,
            ):
                ws.send_json(msg)
                # The daemon acks with 'recording' before the terminal 'audio'.
                response: dict[str, object] = ws.receive_json()
                while response.get("type") == "recording":
                    response = ws.receive_json()

        return response

    def test_api_key_call_bypasses_cache_lookup_and_store(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        monkeypatch.setattr("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path / "cache")
        monkeypatch.setenv("ELEVENLABS_API_KEY", "")

        get_calls: list[tuple[object, ...]] = []
        put_calls: list[tuple[object, ...]] = []

        from punt_vox.daemon.quip_cache import CacheKey as _CacheKey2

        def spy_lookup(_key: _CacheKey2) -> Path | None:
            get_calls.append((_key,))
            return None

        def spy_store(_key: _CacheKey2, source: Path) -> Path | None:
            put_calls.append((_key, source))
            assert isinstance(source, Path)
            return source

        monkeypatch.setattr("punt_vox.daemon.quip_cache.CacheKey.lookup", spy_lookup)
        monkeypatch.setattr("punt_vox.daemon.quip_cache.CacheKey.store", spy_store)

        calls: list[str | None] = []

        resp1 = self._run_record(
            api_key=None,
            text="bypass test phrase",
            calls=calls,
            monkeypatch=monkeypatch,
        )
        assert resp1.get("type") == "audio"
        assert len(get_calls) == 2
        assert len(put_calls) == 1

        resp2 = self._run_record(
            api_key="sk_bypass_test",
            text="bypass test phrase",
            calls=calls,
            monkeypatch=monkeypatch,
        )
        assert resp2.get("type") == "audio"
        assert len(get_calls) == 2
        assert len(put_calls) == 1
        assert len(calls) == 2

    def test_api_key_call_does_not_poison_anonymous_cache(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
        monkeypatch.setattr("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path / "cache")
        calls: list[str | None] = []

        resp1 = self._run_record(
            api_key=None,
            text="shared anon phrase",
            calls=calls,
            monkeypatch=monkeypatch,
        )
        assert resp1.get("type") == "audio"
        assert len(calls) == 1

        resp2 = self._run_record(
            api_key=None,
            text="shared anon phrase",
            calls=calls,
            monkeypatch=monkeypatch,
        )
        assert resp2.get("type") == "audio"
        assert len(calls) == 1

        resp3 = self._run_record(
            api_key="sk_poison_test",
            text="shared anon phrase",
            calls=calls,
            monkeypatch=monkeypatch,
        )
        assert resp3.get("type") == "audio"
        assert len(calls) == 2

        resp4 = self._run_record(
            api_key=None,
            text="shared anon phrase",
            calls=calls,
            monkeypatch=monkeypatch,
        )
        assert resp4.get("type") == "audio"
        assert len(calls) == 2

    def test_per_call_keys_reach_provider_distinct(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        monkeypatch.setenv("ELEVENLABS_API_KEY", "")
        monkeypatch.setattr("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path / "cache")
        calls: list[str | None] = []

        resp1 = self._run_record(
            api_key="sk_A",
            text="billable phrase",
            calls=calls,
            monkeypatch=monkeypatch,
        )
        assert resp1.get("type") == "audio"

        resp2 = self._run_record(
            api_key="sk_B",
            text="billable phrase",
            calls=calls,
            monkeypatch=monkeypatch,
        )
        assert resp2.get("type") == "audio"

        assert calls == ["sk_A", "sk_B"]


class TestSynthesizeFailFast:
    """0-byte synthesis must raise and skip the cache store to avoid poisoning."""

    def test_zero_byte_output_raises_and_skips_cache(self, tmp_path: Path) -> None:
        pipeline = _make_pipeline()

        captured_temp: dict[str, Path] = {}

        def fake_synth(request: object, output_path: Path) -> None:
            output_path.write_bytes(b"")
            captured_temp["path"] = output_path

        provider = MagicMock()
        provider.name = "espeak"

        with (
            patch(
                "punt_vox.daemon.synthesis_backend.get_provider", return_value=provider
            ),
            patch("punt_vox.daemon.quip_cache.CacheKey.lookup", return_value=None),
            patch("punt_vox.daemon.quip_cache.CacheKey.store") as mock_store,
            patch("punt_vox.daemon.temp_synthesis.TTSClient") as mock_client_cls,
        ):
            mock_client = MagicMock()
            mock_client.synthesize = fake_synth
            mock_client_cls.return_value = mock_client

            with pytest.raises(RuntimeError, match="missing or empty"):
                asyncio.run(
                    pipeline.synthesize_to_file(
                        "hello",
                        _default_spec(),
                    )
                )

        mock_store.assert_not_called()
        assert "path" in captured_temp
        assert not captured_temp["path"].exists()

    @pytest.mark.parametrize(
        "error",
        [ValueError("provider rejected"), ConnectionError("unreachable")],
        ids=["caller-error", "transport-error"],
    )
    def test_failed_synthesis_leaves_no_temp_file(
        self,
        error: Exception,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A provider that raises after the temp file exists must not strand it."""
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        pipeline = _make_pipeline()

        def failing_synth(request: object, output_path: Path) -> None:
            output_path.write_bytes(b"partial")
            raise error

        provider = MagicMock()
        provider.name = "elevenlabs"

        with (
            patch(
                "punt_vox.daemon.synthesis_backend.get_provider", return_value=provider
            ),
            patch("punt_vox.daemon.quip_cache.CacheKey.lookup", return_value=None),
            patch("punt_vox.daemon.temp_synthesis.TTSClient") as mock_client_cls,
        ):
            mock_client_cls.return_value.synthesize = failing_synth
            with pytest.raises(type(error)):
                asyncio.run(pipeline.synthesize_to_file("hello", _default_spec()))

        assert list(tmp_path.iterdir()) == []

    def test_cancelled_synthesis_leaves_no_temp_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A cancelled request cannot stop its worker thread, which writes the
        file after the cancel lands; the file goes once the thread is done."""
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        pipeline = _make_pipeline()
        entered, release = threading.Event(), threading.Event()

        def slow_synth(request: object, output_path: Path) -> None:
            entered.set()
            release.wait(timeout=5)
            output_path.write_bytes(b"written after the cancel")

        async def _drive() -> None:
            task = asyncio.create_task(
                pipeline.synthesize_to_file("hello", _default_spec())
            )
            await asyncio.to_thread(entered.wait, 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            release.set()
            for _ in range(200):  # the thread finishes, then the loop cleans up
                if not list(tmp_path.iterdir()):
                    return
                await asyncio.sleep(0.01)

        provider = MagicMock()
        provider.name = "elevenlabs"
        with (
            patch(
                "punt_vox.daemon.synthesis_backend.get_provider", return_value=provider
            ),
            patch("punt_vox.daemon.quip_cache.CacheKey.lookup", return_value=None),
            patch("punt_vox.daemon.temp_synthesis.TTSClient") as mock_client_cls,
        ):
            mock_client_cls.return_value.synthesize = slow_synth
            asyncio.run(_drive())

        assert list(tmp_path.iterdir()) == []

    def test_cancelled_then_failed_synthesis_logs_no_repr(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """An abandoned worker's error is logged by type and message only: a
        repr can quote what the provider was sending, the API key included."""
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        pipeline = _make_pipeline()
        entered, release = threading.Event(), threading.Event()

        def failing_synth(request: object, output_path: Path) -> None:
            entered.set()
            release.wait(timeout=5)
            raise _ReprQuotesTheKeyError

        async def _drive() -> None:
            task = asyncio.create_task(
                pipeline.synthesize_to_file("hello", _default_spec())
            )
            await asyncio.to_thread(entered.wait, 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            release.set()
            for _ in range(200):
                if "cancelled synthesis then failed" in caplog.text:
                    return
                await asyncio.sleep(0.01)

        provider = MagicMock()
        provider.name = "elevenlabs"
        with (
            caplog.at_level(logging.DEBUG, logger="punt_vox.daemon.output_discard"),
            patch(
                "punt_vox.daemon.synthesis_backend.get_provider", return_value=provider
            ),
            patch("punt_vox.daemon.quip_cache.CacheKey.lookup", return_value=None),
            patch("punt_vox.daemon.temp_synthesis.TTSClient") as mock_client_cls,
        ):
            mock_client_cls.return_value.synthesize = failing_synth
            asyncio.run(_drive())

        assert "_ReprQuotesTheKeyError: header cannot be encoded" in caplog.text
        assert "SECRETKEY" not in caplog.text

    def test_cancelled_then_failed_synthesis_cannot_forge_a_log_line(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A late error's message can carry caller text -- a voice name with a
        newline in it; the record stays one line and still names it."""
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        pipeline = _make_pipeline()
        entered, release = threading.Event(), threading.Event()

        def failing_synth(request: object, output_path: Path) -> None:
            entered.set()
            release.wait(timeout=5)
            raise ValueError("voice 'x\nERROR forged record\r' not found")

        async def _drive() -> None:
            task = asyncio.create_task(
                pipeline.synthesize_to_file("hello", _default_spec())
            )
            await asyncio.to_thread(entered.wait, 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            release.set()
            for _ in range(200):
                if "cancelled synthesis then failed" in caplog.text:
                    return
                await asyncio.sleep(0.01)

        provider = MagicMock()
        provider.name = "elevenlabs"
        with (
            caplog.at_level(logging.DEBUG, logger="punt_vox.daemon.output_discard"),
            patch(
                "punt_vox.daemon.synthesis_backend.get_provider", return_value=provider
            ),
            patch("punt_vox.daemon.quip_cache.CacheKey.lookup", return_value=None),
            patch("punt_vox.daemon.temp_synthesis.TTSClient") as mock_client_cls,
        ):
            mock_client_cls.return_value.synthesize = failing_synth
            asyncio.run(_drive())

        [message] = [
            r.getMessage()
            for r in caplog.records
            if "cancelled synthesis then failed" in r.getMessage()
        ]
        assert "\n" not in message
        assert "\r" not in message
        assert "voice 'x\\nERROR forged record\\r' not found" in message


class _ReprQuotesTheKeyError(Exception):
    """An error whose repr quotes its value, as a UnicodeEncodeError's does."""

    def __str__(self) -> str:
        return "header cannot be encoded"

    def __repr__(self) -> str:
        return "_ReprQuotesTheKeyError('Bearer SECRETKEY')"


class TestSynthesizeCacheObservability:
    """synthesize_to_file reports cache hit/miss via SynthesisOutcome.cached."""

    @staticmethod
    def _run(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        requests: list[tuple[str, SynthesisSpec]],
    ) -> tuple[list[SynthesisOutcome], list[str]]:
        """Drive synthesize_to_file over a real temp cache with a counting synth.

        Returns the ordered outcomes and the list of texts actually
        synthesized (one entry per real TTS call, so a cache hit adds none).
        Outcome audio lands under ``tmp_path`` so pytest removes it.
        """
        monkeypatch.setattr("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path)
        audio_dir = tmp_path / "outcomes"
        audio_dir.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(audio_dir))
        synth_calls: list[str] = []
        mp3 = _get_valid_mp3_bytes()

        def fake_synth(request: object, output_path: Path) -> None:
            synth_calls.append(getattr(request, "text", ""))
            output_path.write_bytes(mp3)

        mock_client = MagicMock()
        mock_client.synthesize = fake_synth
        pipeline = _make_pipeline()

        async def _drive() -> list[SynthesisOutcome]:
            return [await pipeline.synthesize_to_file(t, s) for t, s in requests]

        with (
            patch(
                "punt_vox.daemon.synthesis_backend.get_provider",
                return_value=MagicMock(),
            ),
            patch("punt_vox.daemon.temp_synthesis.TTSClient", return_value=mock_client),
        ):
            outcomes = asyncio.run(_drive())
        return outcomes, synth_calls

    @pytest.mark.asyncio
    async def test_cache_write_failure_discards_synthesized_audio(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache_dir = tmp_path / "cache"
        monkeypatch.setattr("punt_vox.daemon.quip_cache.CACHE_DIR", cache_dir)
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

        def synthesize(_: AudioRequest, path: Path) -> None:
            path.write_bytes(_get_valid_mp3_bytes())

        mock_client = MagicMock()
        mock_client.synthesize.side_effect = synthesize
        error = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        with (
            patch("punt_vox.daemon.synthesis_backend.get_provider"),
            patch("punt_vox.daemon.temp_synthesis.TTSClient", return_value=mock_client),
            patch("punt_vox.daemon.quip_cache.shutil.copy2", side_effect=error) as copy,
            pytest.raises(OSError) as raised,
        ):
            await _make_pipeline().synthesize_to_file(
                "hello", _default_spec(provider="openai")
            )

        assert raised.value is error
        mock_client.synthesize.assert_called_once()
        copy.assert_called_once()
        assert list(cache_dir.iterdir()) == []
        assert list(tmp_path.glob("*.mp3")) == []

    @pytest.mark.parametrize("api_key, expected_calls", [(None, 1), ("scoped", 2)])
    def test_concurrent_identical_requests(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        api_key: str | None,
        expected_calls: int,
    ) -> None:
        monkeypatch.setattr("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path)
        spec = _default_spec(provider="openai", api_key=api_key)

        async def drive() -> list[SynthesisOutcome]:
            pipeline = _make_pipeline()
            started = asyncio.Event()
            release = asyncio.Event()

            async def synthesize() -> Path:
                started.set()
                await release.wait()
                output = tmp_path / "output.mp3"
                output.write_bytes(_get_valid_mp3_bytes())
                return output

            with (
                patch("punt_vox.daemon.synthesis_backend.get_provider") as provider,
                patch(
                    "punt_vox.daemon.synthesis.TempFileSynthesis.run",
                    side_effect=synthesize,
                ) as synth,
            ):
                first = asyncio.create_task(pipeline.synthesize_to_file("hello", spec))
                await started.wait()
                second = asyncio.create_task(pipeline.synthesize_to_file("hello", spec))
                await asyncio.sleep(0)
                release.set()
                outcomes = await asyncio.gather(first, second)
                assert synth.call_count == expected_calls
                assert provider.call_count == expected_calls
                return list(outcomes)

        outcomes = asyncio.run(drive())
        assert [outcome.cached for outcome in outcomes] == [False, api_key is None]

    def test_miss_then_hit_flips_cached_without_resynth(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        spec = _default_spec(provider="openai")
        outcomes, synth_calls = self._run(
            tmp_path, monkeypatch, [("hello", spec), ("hello", spec)]
        )

        assert outcomes[0].cached is False
        assert outcomes[1].cached is True
        try:
            assert outcomes[1].path.parent != tmp_path
            assert outcomes[1].path != outcomes[0].path
            assert outcomes[1].path.read_bytes() == outcomes[0].path.read_bytes()
            assert synth_calls == ["hello"]
        finally:
            for outcome in outcomes:
                OutcomeDiscard(outcome).now()

    def test_different_voice_is_a_miss(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        outcomes, synth_calls = self._run(
            tmp_path,
            monkeypatch,
            [
                ("hello", _default_spec(provider="openai", voice="roger")),
                ("hello", _default_spec(provider="openai", voice="alice")),
            ],
        )

        # A different voice is a different cache key -> both miss and synth.
        assert outcomes[0].cached is False
        assert outcomes[1].cached is False
        assert len(synth_calls) == 2

    def test_per_call_api_key_bypasses_cache_is_a_miss(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        spec = _default_spec(provider="openai", api_key="sk-scope")
        outcomes, synth_calls = self._run(
            tmp_path, monkeypatch, [("hello", spec), ("hello", spec)]
        )

        # Per-call api_key bypasses the cache on both calls: always a miss.
        assert outcomes[0].cached is False
        assert outcomes[1].cached is False
        assert len(synth_calls) == 2

    def test_synthesize_emits_single_info(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A fresh anonymous synth logs exactly one plain-sentence INFO."""
        spec = _default_spec(provider="openai")
        with caplog.at_level(logging.INFO, logger="punt_vox.daemon"):
            outcomes, _ = self._run(tmp_path, monkeypatch, [("hello", spec)])

        assert outcomes[0].cached is False
        infos = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
        assert infos == ["synthesized 5 chars, cached"]

    def test_non_anonymous_miss_is_not_marked_cached(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A per-call api_key request is not cached, so no ", cached" suffix."""
        spec = _default_spec(provider="openai", api_key="sk-scope")
        with caplog.at_level(logging.INFO, logger="punt_vox.daemon"):
            outcomes, _ = self._run(tmp_path, monkeypatch, [("hello", spec)])

        assert outcomes[0].cached is False
        infos = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
        assert infos == ["synthesized 5 chars"]
        assert not any("cached" in m for m in infos)

    def test_repeated_hits_normalize_text_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A burst of hits for one long text reuses its normalized speech."""
        SpeechPreparation._speech_body.cache_clear()
        text = "Run `myTool --dry_run` for [the guide](https://example.com). " * 200
        spec = _default_spec(provider="openai")
        with patch(
            "punt_vox.daemon.speech_preparation.SpeechText.for_synthesis",
            autospec=True,
            side_effect=SpeechText.for_synthesis,
        ) as normalize:
            outcomes, synth_calls = self._run(
                tmp_path, monkeypatch, [(text, spec)] * 16
            )

        assert [outcome.cached for outcome in outcomes] == [False] + [True] * 15
        assert len(synth_calls) == 1
        assert normalize.call_count == 1


class TestOpenAIProviderKeyCapture:
    """The key is the one in effect when the provider was built, not at first use.

    voxd swaps OPENAI_API_KEY in for one request's provider construction; a
    cancelled request's worker thread can make the first SDK build after the
    swap is undone and another request's key is in the environment.
    """

    def test_first_build_uses_the_key_from_construction(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "sk-A")
        built: list[object] = []

        def _build(**kwargs: object) -> MagicMock:
            built.append(kwargs.get("api_key"))
            client = MagicMock()
            client.audio.speech.create.return_value.content = b"audio"
            return client

        monkeypatch.setattr("punt_vox.daemon.providers.openai.openai.OpenAI", _build)

        with ApiKeyEnv("openai", "sk-B").applied():
            provider = OpenAIProvider()
        monkeypatch.setenv("OPENAI_API_KEY", "sk-C")
        provider.synthesize(
            AudioRequest(text="hello", voice="nova"), tmp_path / "out.mp3"
        )

        assert built == ["sk-B"]

    def test_health_reports_the_key_from_construction(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        with ApiKeyEnv("openai", "sk-B").applied():
            provider = OpenAIProvider(client=MagicMock())

        key, _ = provider.check_health()

        assert key.passed


@final
class _RecordingBackend:
    """A backend that serves one stand-in provider and records each request."""

    __slots__ = ("_calls", "_provider", "_real")

    _provider: TTSProvider
    _real: SynthesisBackend
    _calls: list[str]

    def __new__(cls, provider: TTSProvider) -> Self:
        self = super().__new__(cls)
        self._provider = provider
        self._real = SynthesisBackend()
        self._calls = []
        return self

    @property
    def calls(self) -> tuple[str, ...]:
        return tuple(self._calls)

    def provider(self, name: str, model: str | None) -> TTSProvider:
        self._calls.append(f"provider:{name}")
        return self._provider

    def key_scope(self, name: str, api_key: str | None) -> ApiKeyEnv:
        self._calls.append(f"key_scope:{name}")
        return self._real.key_scope(name, api_key)

    def cache(
        self,
        normalized: str,
        spec: SynthesisSpec,
        chars_in: int,
        vibe_tags: str | None,
    ) -> SynthesisCache:
        self._calls.append("cache")
        return self._real.cache(normalized, spec, chars_in, vibe_tags)

    def span(
        self, provider: str, text: str, *, cached: bool
    ) -> AbstractContextManager[None]:
        self._calls.append(f"span:{provider}")
        return self._real.span(provider, text, cached=cached)

    def direct_result(self, rc: int | None) -> int | None:
        self._calls.append(f"direct_result:{rc}")
        return self._real.direct_result(rc)


def test_direct_play_runs_through_the_injected_backend() -> None:
    """The pipeline asks the backend it was handed, not the provider registry."""
    provider = MagicMock()
    provider.play_directly = MagicMock(return_value=0)
    backend = _RecordingBackend(cast("TTSProvider", provider))
    pipeline = SynthesisPipeline(
        backend=backend,
        discards=OutputDiscard,
        playback_mutex=PlaybackQueue(SystemPlaybackHost()).mutex,
    )
    results: list[dict[str, object]] = []

    rc = asyncio.run(
        pipeline.try_direct_play(
            "hello",
            _default_spec(),
            admission=CallLine().admit(),
            record_result=_record_result(results),
        )
    )

    assert rc == 0
    provider.play_directly.assert_called_once()
    assert provider.play_directly.call_args.args[0].text == "hello"
    assert results
    assert results[0]["rc"] == 0
    assert backend.calls == (
        "span:espeak",
        "key_scope:espeak",
        "provider:espeak",
        "direct_result:0",
    )
