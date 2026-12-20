"""The provider failures whose message the caller can act on.

Each names something the caller's state or host asked for that the daemon
cannot honour: a provider with no credentials here, credentials the provider
rejected, a provider name the registry does not know, a voice the provider
does not offer, CA certificates that do not trust the provider, or a proxy or
base URL httpx refuses to send a request through. A request handler sends these
verbatim as an ``error`` frame, so the sentence naming the fix reaches the
caller; anything else is a daemon-side fault and is laundered to
``"operation failed"``.

The set is closed on purpose. Every member is a ``ValueError``, but widening the
catch to every ``ValueError`` would report genuine daemon-side bugs -- an
internal invariant that happens to raise one -- as caller rejections.

The two host-configuration errors are defined here, not beside the provider
code that raises them, so the daemon can route on them without importing the
provider layer.
"""

from __future__ import annotations

from typing import ClassVar, Final

from punt_vox.core.types.errors import VoiceNotFoundError
from punt_vox.core.types.provider_errors import (
    ProviderAuthError,
    ProviderUnavailableError,
    UnknownProviderError,
)

__all__ = ["CALLER_ERRORS", "CaBundleError", "ProviderConfigError"]


class CaBundleError(ValueError):
    """TLS verification of the provider's certificate failed.

    A ``ValueError`` because it is a configuration fault, not a transient I/O
    one: retrying with the same environment fails the same way, and the wire
    reply routes a ``ValueError`` message to the caller verbatim.
    """

    # The daemon's audit records classify a rejection by this code, so the
    # provider layer never has to be imported to recognise one.
    rejection_code: ClassVar[str] = "ca_bundle"


class ProviderConfigError(ValueError):
    """A provider request cannot be sent as the host configured it.

    A ``ValueError`` for the reason :class:`CaBundleError` is one: retrying with
    the same environment fails the same way, and the wire reply routes the
    message -- which names the fault and where to look -- to the caller verbatim.
    """

    # Inherited by every subclass: the daemon's audit records classify each
    # by this code without importing the provider layer.
    rejection_code: ClassVar[str] = "provider_config"


CALLER_ERRORS: Final[tuple[type[ValueError], ...]] = (
    ProviderUnavailableError,
    ProviderAuthError,
    UnknownProviderError,
    VoiceNotFoundError,
    CaBundleError,
    ProviderConfigError,
)
