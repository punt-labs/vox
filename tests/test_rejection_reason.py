"""Tests for punt_vox.daemon.rejection_reason -- the fixed audit-code vocabulary."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from _unmet_credential import Unmet

import punt_vox
from punt_vox.core.types.caller_errors import CaBundleError, ProviderConfigError
from punt_vox.core.types.errors import VoiceNotFoundError
from punt_vox.core.types.provider_errors import (
    ProviderAuthError,
    ProviderUnavailableError,
    UnknownProviderError,
)
from punt_vox.daemon.providers.api_key import MalformedApiKeyError
from punt_vox.daemon.providers.provider_faults import UnsendableHeaderError
from punt_vox.daemon.rejection_reason import RejectionReason


@pytest.mark.parametrize(
    ("cause", "reason"),
    [
        (
            ProviderUnavailableError.missing("polly", Unmet("no key")),
            "provider_unavailable",
        ),
        (ProviderAuthError.rejected("openai", 401), "provider_auth"),
        (UnknownProviderError.unknown("ploly", ["polly"]), "unknown_provider"),
        (CaBundleError("untrusted"), "ca_bundle"),
        (ProviderConfigError("bad proxy"), "provider_config"),
    ],
)
def test_each_typed_rejection_has_its_own_code(cause: Exception, reason: str) -> None:
    assert RejectionReason.for_exception(cause) == reason


def test_a_missing_voice_is_voice_not_found() -> None:
    cause = VoiceNotFoundError("nobody", ("alice",))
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


_SOURCE = Path(punt_vox.__file__).parent
_DECLARED = re.compile(r"rejection_code: ClassVar\[str\] = \"([^\"]*)\"")


def test_every_declared_rejection_code_is_in_the_vocabulary() -> None:
    # Scan the source text, not the loaded classes, so a module this test
    # never imports cannot hide a code outside the vocabulary.
    declared = {
        (path.name, code)
        for path in _SOURCE.rglob("*.py")
        for code in _DECLARED.findall(path.read_text(encoding="utf-8"))
    }
    assert {
        ("caller_errors.py", "ca_bundle"),
        ("caller_errors.py", "provider_config"),
    } <= declared
    for _name, code in declared:
        RejectionReason(code)
