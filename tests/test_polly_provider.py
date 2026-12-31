"""Tests for punt_vox.daemon.providers.polly."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
    NoCredentialsError,
    NoRegionError,
)

from punt_vox.core.types.provider_protocols import AudioRequest, VoiceNotFoundError
from punt_vox.daemon.providers.polly import (
    PollyProvider,
    VoiceConfig,
    _best_engine,  # pyright: ignore[reportPrivateUsage]
    _infer_iso_from_bcp47,  # pyright: ignore[reportPrivateUsage]
)


def _make_describe_voices_response(
    voices: list[dict[str, Any]],
) -> dict[str, Any]:
    return {"Voices": voices}


def _voice_entry(
    voice_id: str,
    language: str,
    engines: list[str],
) -> dict[str, Any]:
    return {
        "Id": voice_id,
        "LanguageCode": language,
        "SupportedEngines": engines,
    }


class TestVoiceConfig:
    def test_voice_config_is_frozen(self) -> None:
        cfg = VoiceConfig(voice_id="Joanna", language_code="en-US", engine="neural")
        with pytest.raises(AttributeError):
            cfg.voice_id = "Matthew"  # type: ignore[misc]

    def test_rejects_incomplete_voice_metadata(self) -> None:
        with pytest.raises(ValueError, match="voice catalog entry lacks"):
            VoiceConfig.from_response({"Id": "Joanna"})


class TestBestEngine:
    def test_prefers_neural(self) -> None:
        assert _best_engine(["standard", "neural"]) == "neural"

    def test_prefers_neural_over_generative(self) -> None:
        assert _best_engine(["generative", "neural", "standard"]) == "neural"

    def test_falls_back_to_generative(self) -> None:
        assert _best_engine(["generative", "long-form"]) == "generative"

    def test_standard_only(self) -> None:
        assert _best_engine(["standard"]) == "standard"

    def test_empty_raises(self) -> None:
        with pytest.raises(ValueError, match="no supported engines"):
            _best_engine([])


class TestPollyProviderResolveVoice:
    def test_resolve_cached_voice(self, polly_provider: PollyProvider) -> None:
        result = polly_provider.resolve_voice("joanna")
        assert result == "Joanna"

    def test_resolve_from_api(self) -> None:
        mock_client = MagicMock()
        mock_client.describe_voices.return_value = _make_describe_voices_response(
            [_voice_entry("Joanna", "en-US", ["neural", "standard"])]
        )
        provider = PollyProvider(boto_client=mock_client)
        result = provider.resolve_voice("joanna")
        assert result == "Joanna"

    def test_resolve_case_insensitive(self) -> None:
        mock_client = MagicMock()
        mock_client.describe_voices.return_value = _make_describe_voices_response(
            [_voice_entry("Hans", "de-DE", ["standard"])]
        )
        provider = PollyProvider(boto_client=mock_client)
        result = provider.resolve_voice("HANS")
        assert result == "Hans"

    def test_resolve_unknown_voice_raises(self) -> None:
        mock_client = MagicMock()
        mock_client.describe_voices.return_value = _make_describe_voices_response([])
        provider = PollyProvider(boto_client=mock_client)
        with pytest.raises(VoiceNotFoundError) as exc_info:
            provider.resolve_voice("nonexistent")
        assert exc_info.value.voice_name == "nonexistent"

    def test_caches_api_results(self) -> None:
        mock_client = MagicMock()
        mock_client.describe_voices.return_value = _make_describe_voices_response(
            [_voice_entry("Lucia", "es-ES", ["neural", "standard"])]
        )
        provider = PollyProvider(boto_client=mock_client)
        provider.resolve_voice("lucia")
        provider.resolve_voice("lucia")
        mock_client.describe_voices.assert_called_once()


class TestPollyProviderSynthesize:
    def test_rejected_credentials_during_voice_lookup_leave_no_audio(
        self, mock_boto_client: MagicMock, tmp_path: Path
    ) -> None:
        from botocore.exceptions import ClientError

        from punt_vox.core.types.provider_errors import ProviderAuthError

        mock_boto_client.describe_voices.side_effect = ClientError(
            error_response=cast(
                "Any",
                {
                    "Error": {"Code": "UnrecognizedClientException"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
            ),
            operation_name="DescribeVoices",
        )
        provider = PollyProvider(boto_client=mock_boto_client)
        output = tmp_path / "audio.mp3"

        with pytest.raises(ProviderAuthError) as rejected:
            provider.synthesize(AudioRequest(text="Hello"), output)

        assert rejected.value.provider_name == "polly"
        assert rejected.value.status_code == 403
        assert not output.exists()
        mock_boto_client.synthesize_speech.assert_not_called()

    def test_synthesize_creates_file(
        self,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="hello", voice="joanna", rate=75)
        out = tmp_output_dir / "test.mp3"
        result = polly_provider.synthesize(request, out)
        assert result.path == out
        assert out.exists()
        assert out.stat().st_size > 0

    def test_synthesize_uses_ssml(
        self,
        mock_boto_client: MagicMock,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="Hallo", voice="hans", rate=60)
        out = tmp_output_dir / "hallo.mp3"
        polly_provider.synthesize(request, out)
        call_kwargs = mock_boto_client.synthesize_speech.call_args.kwargs
        assert call_kwargs["TextType"] == "ssml"
        assert '<prosody rate="60%">' in call_kwargs["Text"]
        assert "Hallo" in call_kwargs["Text"]

    def test_synthesize_creates_parent_dirs(
        self, polly_provider: PollyProvider, tmp_path: Path
    ) -> None:
        request = AudioRequest(text="hello", voice="joanna")
        out = tmp_path / "nested" / "dir" / "test.mp3"

        result = polly_provider.synthesize(request, out)

        assert result.path.exists()

    def test_strips_vibe_tags(
        self,
        mock_boto_client: MagicMock,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        """Polly should never see bracketed vibe tags in the SSML text."""
        request = AudioRequest(text="[serious] Hello world", voice="joanna")
        out = tmp_output_dir / "stripped.mp3"

        result = polly_provider.synthesize(request, out)

        call_kwargs = mock_boto_client.synthesize_speech.call_args.kwargs
        assert "[serious]" not in call_kwargs["Text"]
        assert "Hello world" in call_kwargs["Text"]
        assert result.text == "Hello world"

    def test_preserves_non_tag_brackets(
        self,
        mock_boto_client: MagicMock,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        """Brackets with uppercase or numbers should survive stripping."""
        request = AudioRequest(text="See [Figure 1] for details", voice="joanna")
        out = tmp_output_dir / "preserved.mp3"

        result = polly_provider.synthesize(request, out)

        call_kwargs = mock_boto_client.synthesize_speech.call_args.kwargs
        assert "[Figure 1]" in call_kwargs["Text"]
        assert result.text == "See [Figure 1] for details"

    def test_strips_multiple_tags(
        self,
        mock_boto_client: MagicMock,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        """Multiple vibe tags at various positions should all be stripped."""
        request = AudioRequest(
            text="[warm] Start [excited] middle [calm] end",
            voice="joanna",
        )
        out = tmp_output_dir / "multi.mp3"

        result = polly_provider.synthesize(request, out)

        call_kwargs = mock_boto_client.synthesize_speech.call_args.kwargs
        assert "[warm]" not in call_kwargs["Text"]
        assert "[excited]" not in call_kwargs["Text"]
        assert "[calm]" not in call_kwargs["Text"]
        assert "Start" in call_kwargs["Text"]
        assert "middle" in call_kwargs["Text"]
        assert "end" in call_kwargs["Text"]
        assert result.text == "Start middle end"

    def test_synthesize_escapes_ssml_text(
        self,
        mock_boto_client: MagicMock,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="AT&T <b> >")
        out = tmp_output_dir / "escaped.mp3"
        result = polly_provider.synthesize(request, out)
        call_kwargs = mock_boto_client.synthesize_speech.call_args.kwargs
        assert call_kwargs["Text"] == (
            '<speak><prosody rate="100%">AT&amp;T &lt;b&gt; &gt;</prosody></speak>'
        )
        assert result.text == request.text

    def test_synthesize_passes_voice_params(
        self,
        mock_boto_client: MagicMock,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="Hello", voice="tatyana")
        out = tmp_output_dir / "privet.mp3"
        polly_provider.synthesize(request, out)
        call_kwargs = mock_boto_client.synthesize_speech.call_args.kwargs
        assert call_kwargs["VoiceId"] == "Tatyana"
        assert call_kwargs["LanguageCode"] == "ru-RU"
        assert call_kwargs["Engine"] == "standard"

    def test_synthesize_result_metadata(
        self,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="hello", voice="seoyeon")
        out = tmp_output_dir / "korean.mp3"
        result = polly_provider.synthesize(request, out)
        assert result.text == "hello"
        assert result.voice == "Seoyeon"

    def test_synthesize_translates_no_credentials_to_provider_auth_error(
        self,
        mock_boto_client: MagicMock,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        """``NoCredentialsError`` at synthesis time crosses as F3.

        The readiness gate saw a credential chain at F2 (env, profile,
        config file) but boto3 could not resolve one by call time --
        most likely an SSO session that expired between the check and
        the synthesize call. This is a rejected credential (F3), not
        a missing configuration (F2), so it crosses through
        ``WireReply.error`` verbatim rather than the fault path.
        """
        from botocore.exceptions import NoCredentialsError

        from punt_vox.core.types.provider_errors import ProviderAuthError

        mock_boto_client.synthesize_speech.side_effect = NoCredentialsError()
        request = AudioRequest(text="hello", voice="joanna")
        with pytest.raises(ProviderAuthError) as exc_info:
            polly_provider.synthesize(request, tmp_output_dir / "auth.mp3")

        assert str(exc_info.value) == (
            "provider 'polly' rejected the credentials; run `vox doctor`"
        )
        assert exc_info.value.provider_name == "polly"
        assert exc_info.value.status_code is None

    def test_synthesize_translates_expired_token_to_provider_auth_error(
        self,
        mock_boto_client: MagicMock,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        """An ``ExpiredToken`` ClientError crosses as F3 with HTTP 403.

        The AWS auth-family codes are the reliable discriminator --
        ExpiredToken, ExpiredTokenException, InvalidClientTokenId,
        UnrecognizedClientException all mean the credentials were
        rejected. Non-auth codes (ThrottlingException, InternalFailure)
        re-raise unchanged so the broad guard renders them opaquely --
        widening the translation would misclassify SDK/upstream faults
        as credential problems.
        """
        from botocore.exceptions import ClientError

        from punt_vox.core.types.provider_errors import ProviderAuthError

        mock_boto_client.synthesize_speech.side_effect = ClientError(
            # partial payload is fine at runtime; type stub is strict
            error_response=cast(
                "Any",
                {
                    "Error": {"Code": "ExpiredToken", "Message": "token expired"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
            ),
            operation_name="SynthesizeSpeech",
        )
        request = AudioRequest(text="hello", voice="joanna")
        with pytest.raises(ProviderAuthError) as exc_info:
            polly_provider.synthesize(request, tmp_output_dir / "expired.mp3")

        assert str(exc_info.value) == (
            "provider 'polly' rejected the credentials (HTTP 403); run `vox doctor`"
        )
        assert exc_info.value.provider_name == "polly"
        assert exc_info.value.status_code == 403

    def test_synthesize_non_auth_client_error_re_raises_unchanged(
        self,
        mock_boto_client: MagicMock,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        """A ThrottlingException is NOT an auth problem; re-raise unchanged.

        Same discipline as the ElevenLabs non-401 case: only auth-code
        errors translate to ProviderAuthError; genuine SDK/upstream
        faults keep their original exception and fall through to the
        broad guard.
        """
        from botocore.exceptions import ClientError

        mock_boto_client.synthesize_speech.side_effect = ClientError(
            # partial payload is fine at runtime; type stub is strict
            error_response=cast(
                "Any",
                {
                    "Error": {
                        "Code": "ThrottlingException",
                        "Message": "slow down",
                    },
                    "ResponseMetadata": {"HTTPStatusCode": 429},
                },
            ),
            operation_name="SynthesizeSpeech",
        )
        request = AudioRequest(text="hello", voice="joanna")
        with pytest.raises(ClientError) as exc_info:
            polly_provider.synthesize(request, tmp_output_dir / "throttled.mp3")
        # TypedDict access on the SDK stub is nullable; cast to plain
        # object for the assertion since we constructed the payload in
        # the test and know the shape.
        response: Any = exc_info.value.response
        assert response["Error"]["Code"] == "ThrottlingException"


class TestPollyProviderName:
    def test_name(self) -> None:
        provider = PollyProvider(boto_client=MagicMock())
        assert provider.name == "polly"


class TestPollyProviderCheckHealth:
    @patch("punt_vox.daemon.providers.polly.boto3")
    def test_all_pass(self, mock_boto3: MagicMock) -> None:
        mock_sts = MagicMock()
        mock_sts.get_caller_identity.return_value = {"Account": "123456789012"}
        mock_polly = MagicMock()
        mock_polly.describe_voices.return_value = {"Voices": []}

        def client_factory(service: str, **_kw: object) -> MagicMock:
            if service == "sts":
                return mock_sts
            if service == "polly":
                return mock_polly
            return MagicMock()

        mock_boto3.client.side_effect = client_factory
        provider = PollyProvider(boto_client=MagicMock())
        checks = provider.check_health()
        assert len(checks) == 2
        assert all(c.passed for c in checks)

    @patch("punt_vox.daemon.providers.polly.boto3")
    def test_no_credentials(self, mock_boto3: MagicMock) -> None:
        mock_sts = MagicMock()
        mock_sts.get_caller_identity.side_effect = NoCredentialsError()

        def client_factory(service: str, **_kw: object) -> MagicMock:
            if service == "sts":
                return mock_sts
            return MagicMock()

        mock_boto3.client.side_effect = client_factory
        provider = PollyProvider(boto_client=MagicMock())
        checks = provider.check_health()
        assert not checks[0].passed
        assert "not configured" in checks[0].message
        assert checks[1].passed

    @pytest.mark.parametrize(
        ("failure", "credentials_detail", "polly_detail"),
        [
            (
                NoRegionError(),
                "no region set",
                "skipped (no credentials)",
            ),
            (
                EndpointConnectionError(endpoint_url="https://aws.example"),
                "cannot reach AWS",
                "cannot reach AWS",
            ),
            (
                ClientError(
                    {"Error": {"Code": "AccessDenied", "Message": "denied"}},
                    "CheckHealth",
                ),
                "AccessDenied",
                "AccessDenied",
            ),
        ],
    )
    @patch("punt_vox.daemon.providers.polly.boto3")
    def test_both_probes_report_failures(
        self,
        mock_boto3: MagicMock,
        failure: Exception,
        credentials_detail: str,
        polly_detail: str,
    ) -> None:
        mock_boto3.client.side_effect = failure
        provider = PollyProvider(boto_client=MagicMock())

        credentials, access = provider.check_health()

        assert not credentials.passed
        assert credentials.message.startswith("AWS credentials: ")
        assert credentials_detail in credentials.message
        assert not access.passed
        assert access.message.startswith("AWS Polly access: ")
        assert polly_detail in access.message
        assert [args[0] for args, _ in mock_boto3.client.call_args_list] == [
            "sts",
            "polly",
        ]


class TestPollyVoiceLanguageFiltering:
    @pytest.mark.parametrize(
        ("language", "voices"),
        [
            ("en", ["amy", "joanna"]),
            ("ar", ["zeina"]),
            ("zh", ["zhiyu"]),
            ("de", ["hans"]),
            ("cmn", []),
            ("fr", []),
        ],
    )
    def test_list_voices_filters_by_iso_language(
        self, language: str, voices: list[str]
    ) -> None:
        def describe_voices(**_kwargs: object) -> dict[str, Any]:
            return _make_describe_voices_response(
                [
                    _voice_entry("Joanna", "en-US", ["neural"]),
                    _voice_entry("Amy", "en-GB", ["standard"]),
                    _voice_entry("Hans", "de-DE", ["standard"]),
                    _voice_entry("Zeina", "arb", ["standard"]),
                    _voice_entry("Zhiyu", "cmn-CN", ["standard"]),
                ]
            )

        client = MagicMock()
        client.describe_voices.side_effect = describe_voices
        assert PollyProvider(boto_client=client).list_voices(language) == voices


class TestInferIsoFromBcp47:
    def test_mapped_code(self) -> None:
        assert _infer_iso_from_bcp47("en-US") == "en"

    def test_arabic(self) -> None:
        assert _infer_iso_from_bcp47("arb") == "ar"

    def test_chinese(self) -> None:
        assert _infer_iso_from_bcp47("cmn-CN") == "zh"

    def test_unmapped_prefix(self) -> None:
        assert _infer_iso_from_bcp47("en-GB") == "en"

    def test_unmapped_three_letter(self) -> None:
        assert _infer_iso_from_bcp47("xyz") is None


class TestPollyProviderResolveVoiceWithLanguage:
    def test_matching_language(self, polly_provider: PollyProvider) -> None:
        assert polly_provider.resolve_voice("joanna", language="en") == "Joanna"

    def test_mismatching_language(self, polly_provider: PollyProvider) -> None:
        with pytest.raises(ValueError, match="does not support language 'de'"):
            polly_provider.resolve_voice("joanna", language="de")

    def test_no_language_still_works(self, polly_provider: PollyProvider) -> None:
        assert polly_provider.resolve_voice("hans") == "Hans"


class TestPollyProviderGetDefaultVoice:
    def test_known_language(self) -> None:
        provider = PollyProvider(boto_client=MagicMock())
        assert provider.get_default_voice("de") == "vicki"

    def test_english(self) -> None:
        provider = PollyProvider(boto_client=MagicMock())
        assert provider.get_default_voice("en") == "joanna"

    def test_unknown_language(self) -> None:
        provider = PollyProvider(boto_client=MagicMock())
        with pytest.raises(ValueError, match="No default voice"):
            provider.get_default_voice("xx")

    def test_case_insensitive(self) -> None:
        provider = PollyProvider(boto_client=MagicMock())
        assert provider.get_default_voice("DE") == "vicki"


class TestPollyProviderListVoices:
    def test_all_voices(self, polly_provider: PollyProvider) -> None:
        voices = polly_provider.list_voices()
        assert "joanna" in voices
        assert "hans" in voices

    def test_filter_by_language(self, polly_provider: PollyProvider) -> None:
        voices = polly_provider.list_voices(language="en")
        assert "joanna" in voices
        assert "hans" not in voices

    def test_filter_by_language_german(self, polly_provider: PollyProvider) -> None:
        voices = polly_provider.list_voices(language="de")
        assert "hans" in voices
        assert "joanna" not in voices

    def test_sorted(self, polly_provider: PollyProvider) -> None:
        voices = polly_provider.list_voices()
        assert voices == sorted(voices)


class TestPollyProviderInferLanguage:
    def test_english_voice(self, polly_provider: PollyProvider) -> None:
        assert polly_provider.infer_language_from_voice("joanna") == "en"

    def test_german_voice(self, polly_provider: PollyProvider) -> None:
        assert polly_provider.infer_language_from_voice("hans") == "de"

    def test_russian_voice(self, polly_provider: PollyProvider) -> None:
        assert polly_provider.infer_language_from_voice("tatyana") == "ru"

    def test_korean_voice(self, polly_provider: PollyProvider) -> None:
        assert polly_provider.infer_language_from_voice("seoyeon") == "ko"

    def test_unknown_voice_raises(self) -> None:
        mock_client = MagicMock()
        mock_client.describe_voices.return_value = _make_describe_voices_response([])
        provider = PollyProvider(boto_client=mock_client)
        with pytest.raises(VoiceNotFoundError) as exc_info:
            provider.infer_language_from_voice("nonexistent")
        assert exc_info.value.voice_name == "nonexistent"


class TestPollyProviderSynthesizeLanguage:
    def test_infers_language_from_voice(
        self,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="hello", voice="joanna")
        result = polly_provider.synthesize(request, tmp_output_dir / "test.mp3")
        assert result.language == "en"

    def test_explicit_language_preserved(
        self,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="hello", voice="joanna", language="en")
        result = polly_provider.synthesize(request, tmp_output_dir / "test.mp3")
        assert result.language == "en"

    def test_explicit_language_overrides_inference(
        self,
        polly_provider: PollyProvider,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="Guten Tag", voice="hans", language="de")
        result = polly_provider.synthesize(request, tmp_output_dir / "test.mp3")
        assert result.language == "de"
