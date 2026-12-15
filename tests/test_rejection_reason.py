"""Tests for punt_vox.voxd.rejection_reason -- the fixed audit-code vocabulary."""

from __future__ import annotations

import pytest

from punt_vox.providers.api_key import MalformedApiKeyError
from punt_vox.providers.ca_bundle import CaBundleError
from punt_vox.providers.provider_faults import (
    ProviderConfigError,
    UnsendableHeaderError,
)
from punt_vox.types_errors import VoiceNotFoundError
from punt_vox.types_provider_errors import (
    ProviderAuthError,
    ProviderUnavailableError,
    UnknownProviderError,
)
from punt_vox.voxd.rejection_reason import RejectionReason


@pytest.mark.parametrize(
    ("cause", "reason"),
    [
        (ProviderUnavailableError("polly", "no key"), "provider_unavailable"),
        (ProviderAuthError("openai", 401), "provider_auth"),
        (UnknownProviderError("ploly", ["polly"]), "unknown_provider"),
        (CaBundleError("untrusted"), "ca_bundle"),
        (ProviderConfigError("bad proxy"), "provider_config"),
    ],
)
def test_each_typed_rejection_has_its_own_code(cause: Exception, reason: str) -> None:
    assert RejectionReason.for_exception(cause) == reason


def test_a_missing_voice_is_voice_not_found() -> None:
    cause = VoiceNotFoundError("nobody", ["alice"])
    assert RejectionReason.for_exception(cause) == RejectionReason.VOICE_NOT_FOUND


@pytest.mark.parametrize(
    "cause",
    [UnsendableHeaderError("header"), MalformedApiKeyError("key")],
)
def test_a_config_error_subclass_keeps_the_config_code(cause: Exception) -> None:
    assert RejectionReason.for_exception(cause) == RejectionReason.PROVIDER_CONFIG


@pytest.mark.parametrize("cause", ["a plain message", ValueError("bad request")])
def test_anything_else_is_an_invalid_request(cause: str | Exception) -> None:
    assert RejectionReason.for_exception(cause) == RejectionReason.INVALID_REQUEST


def _coded_classes(root: type[BaseException]) -> list[type[BaseException]]:
    found = [root] if "rejection_code" in vars(root) else []
    for sub in root.__subclasses__():
        found.extend(_coded_classes(sub))
    return found


def test_every_declared_rejection_code_is_in_the_vocabulary() -> None:
    coded = _coded_classes(BaseException)
    assert {CaBundleError, ProviderConfigError} <= set(coded)
    for cls in coded:
        RejectionReason(vars(cls)["rejection_code"])
