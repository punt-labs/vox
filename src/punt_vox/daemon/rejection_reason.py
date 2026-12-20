"""Fixed audit codes for caller rejections, independent of rejection details."""

from __future__ import annotations

from enum import StrEnum
from typing import ClassVar, Protocol, runtime_checkable

from punt_vox.core.types.errors import VoiceNotFoundError
from punt_vox.core.types.provider_errors import (
    ProviderAuthError,
    ProviderUnavailableError,
    UnknownProviderError,
)


@runtime_checkable
class _CodedRejection(Protocol):
    """An error that names its own audit code, so it is classified unimported.

    The provider configuration faults (a CA bundle that cannot verify, a
    request httpx will not send) carry ``rejection_code``; reading it keeps
    this domain vocabulary free of any import from the provider layer.
    """

    rejection_code: ClassVar[str]


class RejectionReason(StrEnum):
    """The closed vocabulary permitted in durable rejection records."""

    INVALID_REQUEST = "invalid_request"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_AUTH = "provider_auth"
    UNKNOWN_PROVIDER = "unknown_provider"
    VOICE_NOT_FOUND = "voice_not_found"
    CA_BUNDLE = "ca_bundle"
    PROVIDER_CONFIG = "provider_config"

    @classmethod
    def for_exception(cls, cause: str | Exception) -> RejectionReason:
        """Classify by exception type without inspecting its message.

        Raises:
            ValueError: If an error names a code outside this vocabulary.
        """
        # The four domain errors are matched by type; the provider
        # configuration faults name their own code (see _CodedRejection).
        for exception_type, reason in _REASONS:
            if isinstance(cause, exception_type):
                return reason
        return cls._self_coded(cause)

    @classmethod
    def _self_coded(cls, cause: str | Exception) -> RejectionReason:
        """Return the code an error names for itself, else an invalid request.

        Raises:
            ValueError: If the error names a code outside this vocabulary.
        """
        if isinstance(cause, _CodedRejection):
            return cls(cause.rejection_code)
        return cls.INVALID_REQUEST


_REASONS = (
    (ProviderUnavailableError, RejectionReason.PROVIDER_UNAVAILABLE),
    (ProviderAuthError, RejectionReason.PROVIDER_AUTH),
    (UnknownProviderError, RejectionReason.UNKNOWN_PROVIDER),
    (VoiceNotFoundError, RejectionReason.VOICE_NOT_FOUND),
)
