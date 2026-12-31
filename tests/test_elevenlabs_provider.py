"""Tests for punt_vox.daemon.providers.elevenlabs."""

from __future__ import annotations

import ast
import ssl
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock, patch
from uuid import uuid4

import httpx
import pytest
from elevenlabs.core import ApiError

from punt_vox.core.types.caller_errors import CaBundleError
from punt_vox.core.types.provider_errors import ProviderAuthError
from punt_vox.core.types.provider_protocols import AudioRequest, VoiceNotFoundError
from punt_vox.core.types.voice_tuning import VoiceTuning
from punt_vox.daemon.providers.chunked import ChunkedSynthesis
from punt_vox.daemon.providers.elevenlabs import ElevenLabsProvider
from punt_vox.daemon.providers.elevenlabs_catalog import ElevenLabsCatalog
from punt_vox.daemon.providers.elevenlabs_catalog_entry import (
    _VOICE_CACHE_TTL_S,  # pyright: ignore[reportPrivateUsage]
)
from punt_vox.daemon.providers.elevenlabs_client import VoiceSettings
from punt_vox.daemon.providers.provider_faults import ProviderTransportError
from punt_vox.daemon.providers.provider_status import ProviderStatusError

if TYPE_CHECKING:
    from collections.abc import Iterator


class TestElevenLabsProviderName:
    def test_name(self, elevenlabs_provider: ElevenLabsProvider) -> None:
        assert elevenlabs_provider.name == "elevenlabs"

    def test_default_voice(self, elevenlabs_provider: ElevenLabsProvider) -> None:
        assert elevenlabs_provider.default_voice == "matilda"


class TestElevenLabsSharedCatalog:
    @pytest.fixture(autouse=True)
    def _isolate_catalogs(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(ElevenLabsCatalog, "_shared", OrderedDict())

    def test_raw_id_does_not_fetch_catalog(
        self,
        monkeypatch: pytest.MonkeyPatch,
        mock_elevenlabs_client: MagicMock,
        tmp_path: Path,
    ) -> None:
        monkeypatch.setenv("ELEVENLABS_API_KEY", uuid4().hex)
        with patch(
            "punt_vox.daemon.providers.elevenlabs_client.ElevenLabs",
            return_value=mock_elevenlabs_client,
        ):
            voice_id = "XrExE9yKIg1WjnnlVkGX"
            result = ElevenLabsProvider().synthesize(
                AudioRequest(text="hello", voice=voice_id), tmp_path / "id.mp3"
            )
        assert result.voice == voice_id
        mock_elevenlabs_client.voices.get_all.assert_not_called()

    def test_named_syntheses_reuse_catalog_across_provider_instances(
        self,
        monkeypatch: pytest.MonkeyPatch,
        mock_elevenlabs_client: MagicMock,
        tmp_path: Path,
    ) -> None:
        monkeypatch.setenv("ELEVENLABS_API_KEY", uuid4().hex)
        request = AudioRequest(text="hello", voice="matilda")
        with patch(
            "punt_vox.daemon.providers.elevenlabs_client.ElevenLabs",
            return_value=mock_elevenlabs_client,
        ):
            ElevenLabsProvider().synthesize(request, tmp_path / "first.mp3")
            ElevenLabsProvider(model="eleven_flash_v2_5").synthesize(
                request, tmp_path / "second.mp3"
            )

        mock_elevenlabs_client.voices.get_all.assert_called_once()
        assert mock_elevenlabs_client.text_to_speech.stream.call_count == 2


class TestElevenLabsProviderResolveVoice:
    def test_resolve_cached_voice(
        self, elevenlabs_provider: ElevenLabsProvider
    ) -> None:
        result = elevenlabs_provider.resolve_voice("matilda")
        assert result == "matilda"

    def test_resolve_case_insensitive(
        self, elevenlabs_provider: ElevenLabsProvider
    ) -> None:
        assert elevenlabs_provider.resolve_voice("Matilda") == "matilda"
        assert elevenlabs_provider.resolve_voice("MATILDA") == "matilda"

    def test_resolve_voice_id_directly(
        self, elevenlabs_provider: ElevenLabsProvider
    ) -> None:
        voice_id = "XrExE9yKIg1WjnnlVkGX"
        assert elevenlabs_provider.resolve_voice(voice_id) == voice_id

    def test_resolve_from_api(self, mock_elevenlabs_client: MagicMock) -> None:
        """Voice not in cache triggers API fetch."""
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)
        result = provider.resolve_voice("matilda")
        assert result == "matilda"
        mock_elevenlabs_client.voices.get_all.assert_called_once()

    def test_resolve_short_name_from_api_with_descriptions(
        self, mock_elevenlabs_client: MagicMock
    ) -> None:
        """Lookup of 'matilda' works when API returns description."""
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)
        result = provider.resolve_voice("matilda")
        assert result == "matilda"

        result2 = provider.resolve_voice("Matilda - Knowledgable, Professional")
        assert result2 == "matilda - knowledgable, professional"

    def test_resolve_unknown_raises(
        self, elevenlabs_provider: ElevenLabsProvider
    ) -> None:
        with pytest.raises(VoiceNotFoundError) as exc_info:
            elevenlabs_provider.resolve_voice("nonexistent")
        assert exc_info.value.voice_name == "nonexistent"
        assert isinstance(exc_info.value.available, tuple)
        assert len(exc_info.value.available) > 0
        assert list(exc_info.value.available) == ["drew", "matilda"]

    def test_unknown_voice_keeps_distinct_voices_with_the_same_short_name(
        self, mock_elevenlabs_client: MagicMock, tmp_path: Path
    ) -> None:
        mock_elevenlabs_client.voices.get_all.side_effect = lambda: self._voice_catalog(
            ("Matilda - knowledgable, professional", "XrExE9yKIg1WjnnlVkGX"),
            ("Drew - eloquent, calm", "29vD33N1CtxCmqQRPOHJ"),
            ("Drew - baritone", "AAAAAAAAAAAAAAAAAAAA"),
        )
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)

        with pytest.raises(VoiceNotFoundError) as exc_info:
            provider.resolve_voice("nonexistent")
        assert mock_elevenlabs_client.voices.get_all.call_count == 2

        expected = {
            "drew - baritone": "AAAAAAAAAAAAAAAAAAAA",
            "drew - eloquent, calm": "29vD33N1CtxCmqQRPOHJ",
            "matilda": "XrExE9yKIg1WjnnlVkGX",
        }
        assert list(exc_info.value.available) == list(expected)
        rendered = str(exc_info.value).split(". Available: ", 1)[1]
        assert ast.literal_eval(rendered) == list(expected)

        for name in [*exc_info.value.available, "drew"]:
            provider.synthesize(
                AudioRequest(text="Hello", voice=name), tmp_path / "voice.mp3"
            )
            bound = mock_elevenlabs_client.text_to_speech.stream.call_args
            assert bound.kwargs["voice_id"] == expected.get(
                name, expected["drew - eloquent, calm"]
            )

    def test_unknown_voice_skips_names_interpreted_as_ids(
        self, mock_elevenlabs_client: MagicMock, tmp_path: Path
    ) -> None:
        voice_id = "XrExE9yKIg1WjnnlVkGX"
        mock_elevenlabs_client.voices.get_all.side_effect = lambda: self._voice_catalog(
            ("ABCDEFGHIJKLMNOPQRST - bright, calm", voice_id),
            ("Drew - eloquent, calm", "29vD33N1CtxCmqQRPOHJ"),
        )
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)

        with pytest.raises(VoiceNotFoundError) as exc_info:
            provider.resolve_voice("nonexistent")

        suggestion = "abcdefghijklmnopqrst - bright, calm"
        assert list(exc_info.value.available) == [suggestion, "drew"]
        provider.synthesize(
            AudioRequest(text="Hello", voice=suggestion), tmp_path / "voice.mp3"
        )
        assert (
            mock_elevenlabs_client.text_to_speech.stream.call_args.kwargs["voice_id"]
            == voice_id
        )

    def test_unknown_voice_keeps_a_colliding_full_name_without_a_description(
        self, mock_elevenlabs_client: MagicMock
    ) -> None:
        mock_elevenlabs_client.voices.get_all.side_effect = lambda: self._voice_catalog(
            ("Matilda - knowledgable, professional", "XrExE9yKIg1WjnnlVkGX"),
            ("Drew", "29vD33N1CtxCmqQRPOHJ"),
            ("Drew - baritone", "AAAAAAAAAAAAAAAAAAAA"),
        )
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)

        with pytest.raises(VoiceNotFoundError) as exc_info:
            provider.resolve_voice("nonexistent")

        assert list(exc_info.value.available) == ["drew", "drew - baritone", "matilda"]

    @staticmethod
    def _voice_catalog(*entries: tuple[str, str]) -> SimpleNamespace:
        return SimpleNamespace(
            voices=[
                SimpleNamespace(name=name, voice_id=voice_id)
                for name, voice_id in entries
            ]
        )

    def test_rejected_key_on_voice_lookup_is_provider_auth_error(
        self, mock_elevenlabs_client: MagicMock
    ) -> None:
        """The voice fetch is the first API call a synthesis makes; a revoked key
        must cross as F3 there too, not as a raw ApiError laundered to a fault."""
        from elevenlabs.core import ApiError  # pyright: ignore[reportMissingTypeStubs]

        mock_elevenlabs_client.voices.get_all.side_effect = ApiError(status_code=401)
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)

        with pytest.raises(ProviderAuthError) as exc_info:
            provider.resolve_voice("matilda")

        assert exc_info.value.status_code == 401


class TestElevenLabsProviderSynthesize:
    def test_synthesize_creates_file(
        self,
        elevenlabs_provider: ElevenLabsProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="hello", voice="matilda", rate=100)
        out = tmp_output_dir / "test.mp3"
        result = elevenlabs_provider.synthesize(request, out)
        assert result.path == out
        assert out.exists()
        assert out.stat().st_size > 0

    def test_synthesize_result_metadata(
        self,
        elevenlabs_provider: ElevenLabsProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="hello world", voice="matilda", rate=100)
        out = tmp_output_dir / "meta.mp3"
        result = elevenlabs_provider.synthesize(request, out)
        assert result.text == "hello world"
        assert result.voice == "matilda"
        assert result.path == out

    def test_synthesize_passes_model(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
    ) -> None:
        provider = ElevenLabsProvider(
            model="eleven_turbo_v2_5", client=mock_elevenlabs_client
        )
        request = AudioRequest(text="test", voice="matilda", rate=100)
        out = tmp_output_dir / "model.mp3"
        provider.synthesize(request, out)
        call_kwargs = mock_elevenlabs_client.text_to_speech.stream.call_args.kwargs
        assert call_kwargs["model_id"] == "eleven_turbo_v2_5"

    def test_synthesize_with_voice_settings(
        self,
        mock_elevenlabs_client: MagicMock,
        elevenlabs_provider: ElevenLabsProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(
            text="test",
            voice="matilda",
            rate=100,
            tuning=VoiceTuning(
                stability=0.5,
                similarity=0.7,
                style=0.3,
                speaker_boost=True,
            ),
        )
        out = tmp_output_dir / "settings.mp3"
        elevenlabs_provider.synthesize(request, out)
        call_kwargs = mock_elevenlabs_client.text_to_speech.stream.call_args.kwargs
        assert "voice_settings" in call_kwargs
        vs = call_kwargs["voice_settings"]
        assert vs.stability == 0.5
        assert vs.similarity_boost == 0.7
        assert vs.style == 0.3
        assert vs.use_speaker_boost is True

    def test_partial_voice_settings_mark_only_requested_fields_set(
        self,
        mock_elevenlabs_client: MagicMock,
        elevenlabs_provider: ElevenLabsProvider,
        tmp_output_dir: Path,
    ) -> None:
        """An untouched field stays unset, so the voice keeps its own value."""
        request = AudioRequest(
            text="test", voice="matilda", tuning=VoiceTuning(stability=0.4)
        )
        elevenlabs_provider.synthesize(request, tmp_output_dir / "partial.mp3")
        call_kwargs = mock_elevenlabs_client.text_to_speech.stream.call_args.kwargs
        vs = call_kwargs["voice_settings"]
        assert vs.model_fields_set == {"stability"}
        assert vs.model_dump(exclude_unset=True) == {"stability": 0.4}

    def test_synthesize_without_voice_settings(
        self,
        mock_elevenlabs_client: MagicMock,
        elevenlabs_provider: ElevenLabsProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="test", voice="matilda", rate=100)
        out = tmp_output_dir / "no_settings.mp3"
        elevenlabs_provider.synthesize(request, out)
        call_kwargs = mock_elevenlabs_client.text_to_speech.stream.call_args.kwargs
        assert "voice_settings" not in call_kwargs

    def test_synthesize_chunked_text(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
    ) -> None:
        """Text exceeding model char limit triggers chunked synthesis."""
        provider = ElevenLabsProvider(
            model="eleven_turbo_v2", client=mock_elevenlabs_client
        )
        long_text = "Hello. " * 2000
        request = AudioRequest(text=long_text.strip(), voice="matilda", rate=100)
        out = tmp_output_dir / "chunked.mp3"
        result = provider.synthesize(request, out)
        assert result.path == out
        assert out.exists()
        assert mock_elevenlabs_client.text_to_speech.stream.call_count > 1

    def test_synthesize_translates_401_to_provider_auth_error(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
    ) -> None:
        """A 401 from ElevenLabs at synthesis time crosses as F3.

        Distinct from F2 (readiness gate catches an absent key): here
        the key was PRESENT but rejected. Without this translation the
        SDK's ``ApiError`` falls through to speech_handlers' broad
        ``except Exception`` and gets laundered to ``"operation
        failed"`` -- the exact defect  exists to close.
        """
        from elevenlabs.core import ApiError  # pyright: ignore[reportMissingTypeStubs]

        from punt_vox.core.types.provider_errors import ProviderAuthError

        mock_elevenlabs_client.text_to_speech.stream.side_effect = ApiError(
            status_code=401,
            body={"detail": {"message": "invalid api key"}},
        )
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)
        request = AudioRequest(text="hello", voice="matilda", rate=100)
        with pytest.raises(ProviderAuthError) as exc_info:
            provider.synthesize(request, tmp_output_dir / "auth.mp3")

        assert str(exc_info.value) == (
            "provider 'elevenlabs' rejected the credentials (HTTP 401); "
            "run `vox doctor`"
        )
        assert exc_info.value.provider_name == "elevenlabs"
        assert exc_info.value.status_code == 401

    def test_synthesize_non_401_api_error_is_a_provider_status_error(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
    ) -> None:
        """A rate-limit or upstream 500 is NOT an auth problem.

        Only authentication refusals belong on the reject path. Other answered SDK
        failures remain ProviderStatusError faults, logged with detail rather than
        presented as credential problems.
        """
        from elevenlabs.core import ApiError  # pyright: ignore[reportMissingTypeStubs]

        mock_elevenlabs_client.text_to_speech.stream.side_effect = ApiError(
            status_code=429,
            body={"detail": {"message": "rate limited"}},
        )
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)
        request = AudioRequest(text="hello", voice="matilda", rate=100)
        with pytest.raises(ProviderStatusError) as exc_info:
            provider.synthesize(request, tmp_output_dir / "rate.mp3")
        assert exc_info.value.status_code == 429
        assert exc_info.value.detail == "rate limited"


class TestElevenLabsProviderCheckHealth:
    @patch.dict("os.environ", {"ELEVENLABS_API_KEY": "test-key"})
    def test_all_pass(self, mock_elevenlabs_client: MagicMock) -> None:
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)
        checks = provider.check_health()
        assert len(checks) == 2
        assert all(c.passed for c in checks)
        assert "API key: set" in checks[0].message
        assert "free" in checks[1].message

    @patch.dict("os.environ", {}, clear=True)
    def test_missing_api_key(self) -> None:
        import os

        os.environ.pop("ELEVENLABS_API_KEY", None)
        provider = ElevenLabsProvider(client=MagicMock())
        checks = provider.check_health()
        assert len(checks) == 1
        assert not checks[0].passed
        assert "not set" in checks[0].message

    @patch.dict("os.environ", {"ELEVENLABS_API_KEY": "test-key"})
    def test_auth_error(self, mock_elevenlabs_client: MagicMock) -> None:
        from elevenlabs.core import ApiError  # pyright: ignore[reportMissingTypeStubs]

        mock_elevenlabs_client.user.subscription.get.side_effect = ApiError(
            status_code=401
        )
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)
        checks = provider.check_health()
        assert len(checks) == 2
        assert checks[0].passed
        assert not checks[1].passed


class TestElevenLabsProviderRate:
    @staticmethod
    def _sent_settings(
        client: MagicMock, model: str, rate: int | None, out: Path
    ) -> VoiceSettings | None:
        ElevenLabsProvider(model=model, client=client).synthesize(
            AudioRequest(text="test", voice="matilda", rate=rate), out
        )
        sent = client.text_to_speech.stream.call_args.kwargs
        return cast("VoiceSettings | None", sent.get("voice_settings"))

    @pytest.mark.parametrize(
        ("model", "rate", "speed"),
        [
            ("eleven_multilingual_v2", 90, 0.9),
            ("eleven_multilingual_v2", 120, 1.2),
            ("eleven_flash_v2_5", 110, 1.1),
            ("eleven_turbo_v2_5", 80, 0.8),
            ("eleven_flash_v2_5", 50, 0.7),
            ("eleven_flash_v2_5", 200, 1.2),
        ],
    )
    def test_a_speed_model_receives_the_requested_speed(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
        model: str,
        rate: int,
        speed: float,
    ) -> None:
        settings = self._sent_settings(
            mock_elevenlabs_client, model, rate, tmp_output_dir / "a.mp3"
        )
        assert settings is not None
        assert settings.speed == pytest.approx(speed)

    @pytest.mark.parametrize("model", ["eleven_v3", "eleven_v4"])
    @pytest.mark.parametrize("rate", [90, 100, 120])
    def test_a_model_without_speed_sends_none(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
        model: str,
        rate: int,
    ) -> None:
        assert (
            self._sent_settings(
                mock_elevenlabs_client, model, rate, tmp_output_dir / "b.mp3"
            )
            is None
        )

    @pytest.mark.parametrize("rate", [None, 100])
    def test_normal_speed_leaves_the_voice_settings_alone(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
        rate: int | None,
    ) -> None:
        assert (
            self._sent_settings(
                mock_elevenlabs_client,
                "eleven_flash_v2_5",
                rate,
                tmp_output_dir / "c.mp3",
            )
            is None
        )

    def test_speed_travels_with_the_other_tuning_fields(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
    ) -> None:
        ElevenLabsProvider(
            model="eleven_flash_v2_5", client=mock_elevenlabs_client
        ).synthesize(
            AudioRequest(
                text="test",
                voice="matilda",
                rate=120,
                tuning=VoiceTuning(stability=0.5),
            ),
            tmp_output_dir / "d.mp3",
        )
        settings = mock_elevenlabs_client.text_to_speech.stream.call_args.kwargs[
            "voice_settings"
        ]
        assert settings.speed == pytest.approx(1.2)
        assert settings.stability == 0.5
        assert settings.style is None

    def test_changing_the_rate_changes_the_sdk_request_on_a_speed_model(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
    ) -> None:
        stream = mock_elevenlabs_client.text_to_speech.stream
        provider = ElevenLabsProvider(
            model="eleven_multilingual_v2", client=mock_elevenlabs_client
        )
        for rate in (90, 120):
            provider.synthesize(
                AudioRequest(text="test", voice="matilda", rate=rate),
                tmp_output_dir / f"{rate}.mp3",
            )
        slow, fast = stream.call_args_list
        assert slow.kwargs["voice_settings"].speed == pytest.approx(0.9)
        assert fast.kwargs["voice_settings"].speed == pytest.approx(1.2)


class TestElevenLabsProviderDefaultModel:
    def test_default_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("TTS_MODEL", raising=False)
        provider = ElevenLabsProvider(client=MagicMock())
        assert provider._model == "eleven_v3"  # pyright: ignore[reportPrivateUsage]

    def test_default_supports_expressive_tags(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("TTS_MODEL", raising=False)
        provider = ElevenLabsProvider(client=MagicMock())
        assert provider.supports_expressive_tags is True

    def test_explicit_model(self) -> None:
        provider = ElevenLabsProvider(model="eleven_turbo_v2_5", client=MagicMock())
        assert provider._model == "eleven_turbo_v2_5"  # pyright: ignore[reportPrivateUsage]

    @patch.dict("os.environ", {"TTS_MODEL": "eleven_turbo_v2"})
    def test_env_var_does_not_override_default(self) -> None:
        """State (or an explicit kwarg) is authoritative -- not the env.

        The ``TTS_MODEL`` env probe was the same substitution defect
        the provider gate closes, one field over (design §3.9). With
        no explicit ``model=`` and the env var set to a different
        value, the constructor still picks ``_DEFAULT_MODEL``.
        """
        provider = ElevenLabsProvider(client=MagicMock())
        assert provider._model == "eleven_v3"  # pyright: ignore[reportPrivateUsage]

    @patch.dict("os.environ", {"TTS_MODEL": "eleven_turbo_v2"})
    def test_explicit_wins_over_env(self) -> None:
        provider = ElevenLabsProvider(model="eleven_v3", client=MagicMock())
        assert provider._model == "eleven_v3"  # pyright: ignore[reportPrivateUsage]

    def test_expressive_tags_supported_on_v3(self) -> None:
        provider = ElevenLabsProvider(model="eleven_v3", client=MagicMock())
        assert provider.supports_expressive_tags is True

    def test_expressive_tags_not_supported_on_flash(self) -> None:
        provider = ElevenLabsProvider(model="eleven_flash_v2_5", client=MagicMock())
        assert provider.supports_expressive_tags is False

    def test_expressive_tags_not_supported_on_turbo(self) -> None:
        provider = ElevenLabsProvider(model="eleven_turbo_v2_5", client=MagicMock())
        assert provider.supports_expressive_tags is False

    @pytest.mark.parametrize(
        ("model", "text", "spoken"),
        [
            ("eleven_v3", "[serious] Hello world", "[serious] Hello world"),
            ("eleven_flash_v2_5", "[warm] Hello world", "Hello world"),
        ],
        ids=["v3-preserves-tags", "flash-strips-tags"],
    )
    def test_only_a_model_that_interprets_tags_receives_them(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
        model: str,
        text: str,
        spoken: str,
    ) -> None:
        provider = ElevenLabsProvider(model=model, client=mock_elevenlabs_client)
        request = AudioRequest(text=text, voice="matilda")

        result = provider.synthesize(request, tmp_output_dir / "out.mp3")

        call_kwargs = mock_elevenlabs_client.text_to_speech.stream.call_args.kwargs
        assert call_kwargs["text"] == spoken
        assert result.text == spoken

    def test_model_supports_expressive_tags_classmethod_v3(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("TTS_MODEL", raising=False)
        assert ElevenLabsProvider.model_supports_expressive_tags("eleven_v3") is True

    def test_model_supports_expressive_tags_classmethod_flash(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("TTS_MODEL", raising=False)
        assert (
            ElevenLabsProvider.model_supports_expressive_tags("eleven_flash_v2_5")
            is False
        )

    def test_model_supports_expressive_tags_classmethod_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("TTS_MODEL", raising=False)
        assert ElevenLabsProvider.model_supports_expressive_tags(None) is True

    def test_model_supports_expressive_tags_env_does_not_override(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``TTS_MODEL`` is not consulted (design §3.9): with the env set
        to a non-expressive model and no arg, the classmethod still uses
        the provider default (``eleven_v3``), which IS expressive."""
        monkeypatch.setenv("TTS_MODEL", "eleven_flash_v2_5")
        assert ElevenLabsProvider.model_supports_expressive_tags(None) is True

    def test_model_supports_expressive_tags_explicit_beats_absent_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("TTS_MODEL", raising=False)
        assert ElevenLabsProvider.model_supports_expressive_tags("eleven_v3") is True


class TestElevenLabsProviderCharLimits:
    @pytest.mark.parametrize("tag_letters", [4997, 4996])
    def test_vibe_cue_must_leave_room_for_speech(
        self, mock_elevenlabs_client: MagicMock, tmp_path: Path, tag_letters: int
    ) -> None:
        provider = ElevenLabsProvider(model="eleven_v3", client=mock_elevenlabs_client)
        request = AudioRequest(text="Hello.", vibe_tags=f"[{'a' * tag_letters}]")
        with pytest.raises(
            ValueError, match="vibe cue leaves too little room for speech"
        ):
            provider.synthesize(request, tmp_path / "speech.mp3")
        mock_elevenlabs_client.text_to_speech.stream.assert_not_called()

    def test_long_vibe_cue_can_fit_one_call(
        self, mock_elevenlabs_client: MagicMock, tmp_path: Path
    ) -> None:
        provider = ElevenLabsProvider(model="eleven_v3", client=mock_elevenlabs_client)
        cue = f"[{'a' * 4991}]"
        request = AudioRequest(text="Hello.", vibe_tags=cue)
        provider.synthesize(request, tmp_path / "speech.mp3")
        outbound = mock_elevenlabs_client.text_to_speech.stream.call_args.kwargs["text"]
        assert outbound == f"{cue} Hello."
        assert len(outbound) == 5_000

    def test_v3_chunks_above_5k(self) -> None:
        """eleven_v3 should chunk text exceeding 5,000 chars."""
        provider = ElevenLabsProvider(model="eleven_v3", client=MagicMock())
        text = "a" * 5_001
        request = AudioRequest(text=text, voice="XrExE9yKIg1WjnnlVkGX")
        with (
            patch.object(ChunkedSynthesis, "synthesize") as mock_chunked,
            patch.object(provider, "_single_synthesize"),
        ):
            provider.synthesize(request, Path("/scratch/out.mp3"))
            mock_chunked.assert_called_once()

    def test_flash_single_call_under_40k(self) -> None:
        """eleven_flash_v2_5 should use single call for text under 40k."""
        provider = ElevenLabsProvider(model="eleven_flash_v2_5", client=MagicMock())
        text = "a" * 10_000
        request = AudioRequest(text=text, voice="XrExE9yKIg1WjnnlVkGX")
        with (
            patch.object(provider, "_single_synthesize") as mock_single,
            patch.object(ChunkedSynthesis, "synthesize"),
        ):
            provider.synthesize(request, Path("/scratch/out.mp3"))
            mock_single.assert_called_once()


class TestElevenLabsProviderLanguageSupport:
    def test_resolve_voice_with_language(
        self, elevenlabs_provider: ElevenLabsProvider
    ) -> None:
        result = elevenlabs_provider.resolve_voice("matilda", language="de")
        assert result == "matilda"

    def test_get_default_voice_any_language(
        self, elevenlabs_provider: ElevenLabsProvider
    ) -> None:
        assert elevenlabs_provider.get_default_voice("de") == "matilda"
        assert elevenlabs_provider.get_default_voice("ja") == "matilda"

    def test_list_voices_returns_short_names(
        self, elevenlabs_provider: ElevenLabsProvider
    ) -> None:
        voices = elevenlabs_provider.list_voices()
        assert "drew" in voices
        assert "matilda" in voices
        for v in voices:
            assert " - " not in v

    def test_list_voices_ignores_language(
        self, elevenlabs_provider: ElevenLabsProvider
    ) -> None:
        all_voices = elevenlabs_provider.list_voices()
        filtered = elevenlabs_provider.list_voices(language="de")
        assert all_voices == filtered

    def test_list_voices_sorted(self, elevenlabs_provider: ElevenLabsProvider) -> None:
        voices = elevenlabs_provider.list_voices()
        assert voices == sorted(voices)

    def test_infer_language_returns_none(
        self, elevenlabs_provider: ElevenLabsProvider
    ) -> None:
        assert elevenlabs_provider.infer_language_from_voice("matilda") is None

    def test_synthesize_preserves_language(
        self,
        elevenlabs_provider: ElevenLabsProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(
            text="Guten Tag", voice="matilda", rate=100, language="de"
        )
        result = elevenlabs_provider.synthesize(
            request,
            tmp_output_dir / "test.mp3",
        )
        assert result.language == "de"

    def test_synthesize_no_language(
        self,
        elevenlabs_provider: ElevenLabsProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="hello", voice="matilda", rate=100)
        result = elevenlabs_provider.synthesize(
            request,
            tmp_output_dir / "test.mp3",
        )
        assert result.language is None


class TestElevenLabsVoiceCacheTTL:
    """Voice cache TTL: stale cache triggers re-fetch, fresh does not."""

    @pytest.fixture
    def clock(self) -> Iterator[MagicMock]:
        with patch("punt_vox.daemon.providers.voice_resolver.time") as resolver_clock:
            resolver_clock.monotonic.return_value = 100.0
            yield resolver_clock.monotonic

    def test_no_refetch_within_ttl(
        self,
        mock_elevenlabs_client: MagicMock,
    ) -> None:
        """Within TTL, a second call does not re-fetch from the API."""
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)
        provider.list_voices()
        assert mock_elevenlabs_client.voices.get_all.call_count == 1
        provider.list_voices()
        assert mock_elevenlabs_client.voices.get_all.call_count == 1

    def test_refetch_after_ttl_expires(
        self,
        mock_elevenlabs_client: MagicMock,
        clock: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The original TTL also expires a catalog shared by new clients."""
        monkeypatch.setenv("ELEVENLABS_API_KEY", uuid4().hex)
        with patch(
            "punt_vox.daemon.providers.elevenlabs_client.ElevenLabs",
            return_value=mock_elevenlabs_client,
        ):
            ElevenLabsProvider().resolve_voice("matilda")
            mock_elevenlabs_client.voices.get_all.assert_called_once()
            clock.return_value += _VOICE_CACHE_TTL_S + 1
            ElevenLabsProvider().resolve_voice("matilda")
        assert mock_elevenlabs_client.voices.get_all.call_count == 2

    def test_new_voice_found_after_ttl_expiry(
        self,
        mock_elevenlabs_client: MagicMock,
        clock: MagicMock,
    ) -> None:
        """A voice added after initial fetch is found after TTL expiry."""
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)
        provider.list_voices()

        with pytest.raises(VoiceNotFoundError):
            provider.resolve_voice("aria")

        voice_aria = MagicMock()
        voice_aria.name = "Aria - Expressive, warm"
        voice_aria.voice_id = "9BWtsMINqrJLrRacOk9x"

        old_voices = mock_elevenlabs_client.voices.get_all.return_value.voices
        updated_response = MagicMock()
        updated_response.voices = [*list(old_voices), voice_aria]
        mock_elevenlabs_client.voices.get_all.return_value = updated_response

        clock.return_value += _VOICE_CACHE_TTL_S + 1

        result = provider.resolve_voice("aria")
        assert result == "aria"

    def test_deleted_voice_removed_after_ttl_expiry(
        self,
        mock_elevenlabs_client: MagicMock,
        clock: MagicMock,
    ) -> None:
        """A voice removed from the account disappears after TTL expiry."""
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)
        voices = provider.list_voices()
        assert "drew" in voices

        voice_matilda = MagicMock()
        voice_matilda.name = "Matilda - Knowledgable, Professional"
        voice_matilda.voice_id = "XrExE9yKIg1WjnnlVkGX"
        updated_response = MagicMock()
        updated_response.voices = [voice_matilda]
        mock_elevenlabs_client.voices.get_all.return_value = updated_response

        clock.return_value += _VOICE_CACHE_TTL_S + 1
        voices_after = provider.list_voices()
        assert "drew" not in voices_after

    def test_cache_miss_forces_single_refetch_then_cooldown(
        self,
        mock_elevenlabs_client: MagicMock,
    ) -> None:
        """Cache miss forces one re-fetch; repeated misses are rate-limited."""
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)
        provider.list_voices()
        assert mock_elevenlabs_client.voices.get_all.call_count == 1

        with pytest.raises(VoiceNotFoundError):
            provider.resolve_voice("zzz_unknown")
        assert mock_elevenlabs_client.voices.get_all.call_count == 2

        with pytest.raises(VoiceNotFoundError):
            provider.resolve_voice("zzz_unknown")
        assert mock_elevenlabs_client.voices.get_all.call_count == 2

        with pytest.raises(VoiceNotFoundError):
            provider.resolve_voice("yyy_also_unknown")
        assert mock_elevenlabs_client.voices.get_all.call_count == 2


class TestElevenLabsProviderBadCaBundle:
    """An unloadable ``SSL_CERT_FILE`` fails the call that needs TLS, by name."""

    @pytest.fixture
    def missing_ca(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        cafile = tmp_path / "gone" / "ca-bundle.pem"
        monkeypatch.setenv("SSL_CERT_FILE", str(cafile))
        monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
        return cafile

    def test_construction_succeeds(self, missing_ca: Path) -> None:
        provider = ElevenLabsProvider()

        assert provider.name == "elevenlabs"

    def test_synthesize_names_the_bundle(
        self, missing_ca: Path, tmp_output_dir: Path
    ) -> None:
        provider = ElevenLabsProvider()
        request = AudioRequest(text="hello", voice="matilda")

        with pytest.raises(CaBundleError) as info:
            provider.synthesize(request, tmp_output_dir / "out.mp3")

        assert "SSL_CERT_FILE" in str(info.value)
        assert str(missing_ca) not in str(info.value)

    def test_check_health_reports_the_bundle(self, missing_ca: Path) -> None:
        key, subscription = ElevenLabsProvider().check_health()

        assert key.passed
        assert not subscription.passed
        assert "SSL_CERT_FILE" in subscription.message
        assert str(missing_ca) not in subscription.message


class TestElevenLabsProviderUnnamedVoice:
    def test_unnamed_voice_is_skipped_by_name_lookup(
        self, mock_elevenlabs_client: MagicMock
    ) -> None:
        """The SDK types ``Voice.name`` as optional; a nameless voice adds no key."""
        unnamed = MagicMock()
        unnamed.name = None
        unnamed.voice_id = "AAAAAAAAAAAAAAAAAAAA"
        mock_elevenlabs_client.voices.get_all.return_value.voices.append(unnamed)
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)

        assert provider.list_voices() == ["drew", "matilda"]


def _raising_stream(error: Exception, *chunks: bytes) -> Iterator[bytes]:
    """Mimic the SDK's lazy ``stream()``: nothing happens until iterated."""
    yield from chunks
    raise error


class TestElevenLabsProviderStreamFailures:
    """The SDK's ``stream()`` is a generator: its errors arrive on iteration."""

    @pytest.fixture
    def provider(self, mock_elevenlabs_client: MagicMock) -> ElevenLabsProvider:
        return ElevenLabsProvider(client=mock_elevenlabs_client)

    @staticmethod
    def _fail_with(client: MagicMock, error: Exception, *chunks: bytes) -> None:
        client.text_to_speech.stream.side_effect = (
            lambda **_kwargs: _raising_stream(error, *chunks)  # pyright: ignore[reportUnknownLambdaType]
        )

    def test_401_on_first_chunk_is_provider_auth_error(
        self,
        provider: ElevenLabsProvider,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
    ) -> None:
        self._fail_with(mock_elevenlabs_client, ApiError(status_code=401))
        request = AudioRequest(text="hello", voice="matilda")

        with pytest.raises(ProviderAuthError):
            provider.synthesize(request, tmp_output_dir / "auth.mp3")

    def test_other_api_error_on_first_chunk_is_a_provider_status_error(
        self,
        provider: ElevenLabsProvider,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
    ) -> None:
        self._fail_with(mock_elevenlabs_client, ApiError(status_code=500))
        request = AudioRequest(text="hello", voice="matilda")

        with pytest.raises(ProviderStatusError):
            provider.synthesize(request, tmp_output_dir / "fault.mp3")

    def test_mid_stream_failure_leaves_no_partial_file(
        self,
        provider: ElevenLabsProvider,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
    ) -> None:
        self._fail_with(
            mock_elevenlabs_client, httpx.ReadError("dropped"), b"\xff\xfb" * 64
        )
        out = tmp_output_dir / "partial.mp3"

        with pytest.raises(ProviderTransportError):
            provider.synthesize(AudioRequest(text="hello", voice="matilda"), out)

        assert list(tmp_output_dir.iterdir()) == []

    def test_transport_error_is_transient_and_chained(
        self,
        provider: ElevenLabsProvider,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("SSL_CERT_FILE", raising=False)
        cause = httpx.ConnectError("refused")
        self._fail_with(mock_elevenlabs_client, cause)

        with pytest.raises(ProviderTransportError) as info:
            provider.synthesize(
                AudioRequest(text="hello", voice="matilda"),
                tmp_output_dir / "net.mp3",
            )

        assert info.value.__cause__ is cause

    def test_tls_verify_failure_with_bundle_set_names_the_variable(
        self,
        provider: ElevenLabsProvider,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SSL_CERT_FILE", "/etc/private/ca.pem")
        error = httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED]")
        error.__cause__ = ssl.SSLCertVerificationError(1, "verify failed")
        self._fail_with(mock_elevenlabs_client, error)

        with pytest.raises(CaBundleError, match="SSL_CERT_FILE") as info:
            provider.synthesize(
                AudioRequest(text="hello", voice="matilda"),
                tmp_output_dir / "tls.mp3",
            )

        assert "/etc/private/ca.pem" not in str(info.value)

    def test_success_writes_the_whole_stream(
        self,
        provider: ElevenLabsProvider,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
    ) -> None:
        mock_elevenlabs_client.text_to_speech.stream.side_effect = (
            lambda **_kwargs: iter([b"ab", b"cd"])  # pyright: ignore[reportUnknownLambdaType]
        )
        out = tmp_output_dir / "whole.mp3"

        provider.synthesize(AudioRequest(text="hello", voice="matilda"), out)

        assert out.read_bytes() == b"abcd"
        assert list(tmp_output_dir.iterdir()) == [out]


class TestElevenLabsProviderVoiceFetchTransport:
    """Resolving a voice name fetches the roster: the same request, the same rules."""

    def test_tls_verify_failure_names_the_variable(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SSL_CERT_FILE", "/etc/private/ca.pem")
        error = httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED]")
        error.__cause__ = ssl.SSLCertVerificationError(1, "verify failed")
        mock_elevenlabs_client.voices.get_all.side_effect = error
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)

        with pytest.raises(CaBundleError, match="SSL_CERT_FILE"):
            provider.synthesize(
                AudioRequest(text="hello", voice="matilda"),
                tmp_output_dir / "out.mp3",
            )

    def test_connection_failure_is_transient(
        self,
        mock_elevenlabs_client: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("SSL_CERT_FILE", raising=False)
        mock_elevenlabs_client.voices.get_all.side_effect = httpx.ConnectError("no")
        provider = ElevenLabsProvider(client=mock_elevenlabs_client)

        with pytest.raises(ProviderTransportError):
            provider.list_voices()
