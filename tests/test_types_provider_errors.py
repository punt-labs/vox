"""Tests for :mod:`punt_vox.core.types.provider_errors`.

Every assertion is on the FULL rendered message (never a substring):
an exception built from several arguments renders as their tuple repr,
and a substring match passes against that repr. That is exactly how the
earlier ``VoiceNotFoundError`` defect survived review, so this suite is
deliberately strict.
"""

from __future__ import annotations

import pytest
from _unmet_credential import Unmet

from punt_vox.core.types.provider_errors import (
    ProviderAuthError,
    ProviderUnavailableError,
    UnknownProviderError,
)


class TestProviderUnavailableError:
    """The daemon's F2 failure; verbatim message + typed fields."""

    def test_renders_the_detail_not_a_tuple_repr(self) -> None:
        detail = (
            "provider 'polly' is configured but voxd has no AWS credentials "
            "(AWS_PROFILE, or AWS_ACCESS_KEY_ID + AWS_SECRET_ACCESS_KEY); "
            "run `vox doctor`"
        )
        exc = ProviderUnavailableError.missing("polly", Unmet(detail))
        assert str(exc) == detail
        assert exc.provider_name == "polly"

    def test_is_a_valueerror(self) -> None:
        # Load-bearing: WireReply routes ValueError to error() (verbatim)
        # rather than fault() ("operation failed").
        exc = ProviderUnavailableError.missing("polly", Unmet("detail"))
        assert isinstance(exc, ValueError)

    def test_str_survives_reraise(self) -> None:
        # ``raise ... from ...`` runs through BaseException.__init__ again;
        # __str__ has to keep rendering the detail regardless.
        detail = "detail sentence"
        with pytest.raises(ProviderUnavailableError) as exc_info:
            try:
                raise ValueError("inner")
            except ValueError as inner:
                raise ProviderUnavailableError.missing(
                    "polly", Unmet(detail)
                ) from inner
        assert str(exc_info.value) == detail


class TestProviderAuthError:
    """The daemon's F3 failure; a network-only fact from the SDK, typed."""

    def test_renders_with_status_code(self) -> None:
        exc = ProviderAuthError.rejected("elevenlabs", 401)
        assert str(exc) == (
            "provider 'elevenlabs' rejected the credentials (HTTP 401); "
            "run `vox doctor`"
        )
        assert exc.provider_name == "elevenlabs"
        assert exc.status_code == 401

    def test_renders_without_status_code(self) -> None:
        exc = ProviderAuthError.rejected("polly")
        assert str(exc) == (
            "provider 'polly' rejected the credentials; run `vox doctor`"
        )
        assert exc.status_code is None

    def test_is_a_valueerror(self) -> None:
        assert isinstance(ProviderAuthError.rejected("openai", 401), ValueError)


class TestUnknownProviderError:
    """The F4 failure: hand-edited provider name the registry does not know."""

    def test_renders_the_sentence_not_a_tuple_repr(self) -> None:
        exc = UnknownProviderError.unknown("ploly", ["elevenlabs", "openai", "polly"])
        assert str(exc) == (
            "Unknown provider 'ploly'. Available: elevenlabs, openai, polly"
        )
        assert exc.provider_name == "ploly"
        assert exc.available == ["elevenlabs", "openai", "polly"]

    def test_is_a_valueerror(self) -> None:
        # Load-bearing on the voices path: system_handlers' reject_or_fault
        # classifies ValueError as a client rejection and sends the
        # message verbatim through WireReply.error.
        assert isinstance(UnknownProviderError.unknown("x", ["a"]), ValueError)

    def test_available_is_a_defensive_copy(self) -> None:
        # The tuple copy in unknown() guards str(exc) too: mutating the list
        # after raise must not change what the exception renders.
        available = ["a", "b"]
        exc = UnknownProviderError.unknown("x", available)
        available.append("c")
        assert exc.available == ["a", "b"]
        assert str(exc) == "Unknown provider 'x'. Available: a, b"


class TestRepr:
    """repr names the structured fields, for a developer reading a log or a trace."""

    def test_unavailable(self) -> None:
        exc = ProviderUnavailableError.missing("polly", Unmet("no key"))
        assert repr(exc) == "ProviderUnavailableError('polly', detail='no key')"

    def test_auth_with_and_without_status(self) -> None:
        assert repr(ProviderAuthError.rejected("openai", 401)) == (
            "ProviderAuthError('openai', status_code=401)"
        )
        assert repr(ProviderAuthError.rejected("polly")) == (
            "ProviderAuthError('polly', status_code=None)"
        )

    def test_unknown(self) -> None:
        exc = UnknownProviderError.unknown("ploly", ["polly", "say"])
        assert repr(exc) == "UnknownProviderError.unknown('ploly', ['polly', 'say'])"
