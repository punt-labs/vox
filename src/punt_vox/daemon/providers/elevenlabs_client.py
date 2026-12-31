"""The ElevenLabs SDK client every ElevenLabs provider shares, built on first use.

A provider holds an :class:`ElevenLabsClient` and asks it for the SDK only when
it is about to call the API, so composing the daemon never touches the TLS
stack and a bad ``SSL_CERT_FILE`` cannot stop voxd from booting. The deferral
and the naming of a bad bundle live in
:class:`~punt_vox.daemon.providers.lazy_sdk.LazySdk`; this class adds what is
ElevenLabs-specific -- the key and the account's health.

This is the one module that imports the ElevenLabs SDK. What the providers need
of it -- the client type their tests stand in for, the request and response models
they build and read -- is re-exported here, and every error the SDK raises
leaves as a vox type, so nothing past the providers knows the SDK exists.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

import httpx
from elevenlabs.client import ElevenLabs
from elevenlabs.core import ApiError, ParsingError
from elevenlabs.types import (
    SpeechToTextChunkResponseModel,
    SpeechToTextWordResponseModel,
    VoiceSettings,
)

from punt_vox.core.types.provider_protocols import HealthCheck
from punt_vox.daemon.providers.elevenlabs_answer import ElevenLabsAnswer
from punt_vox.daemon.providers.elevenlabs_credential import ElevenLabsCredential
from punt_vox.daemon.providers.lazy_sdk import LazySdk
from punt_vox.daemon.providers.provider_faults import TRANSPORT_ERRORS
from punt_vox.daemon.providers.provider_refusal import ProviderRefusalError
from punt_vox.daemon.providers.provider_status import ProviderStatusError
from punt_vox.daemon.providers.stream_file import write_stream

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

__all__ = [
    "ElevenLabs",
    "ElevenLabsClient",
    "SpeechToTextChunkResponseModel",
    "SpeechToTextWordResponseModel",
    "VoiceSettings",
]


@final
class ElevenLabsClient:
    """Own one ElevenLabs SDK client: build it on first use, report its health.

    The key is the one in effect when this client's owner was constructed, not
    when the SDK is first built. voxd swaps ``ELEVENLABS_API_KEY`` in the
    environment for the length of a request that carries its own key: a
    provider built inside that window is built for that request and holds that
    caller's key, while the music provider, built at boot, holds the daemon's.
    Reading the key at the first SDK build instead would let a long-lived
    client's build land inside some request's window and keep that caller's
    key for every later use.

    An answered failure is translated here, once, for every call site that goes
    through :meth:`call` -- text-to-speech, the voice list, speech-to-text,
    music, and the subscription check -- by
    :class:`~punt_vox.daemon.providers.elevenlabs_answer.ElevenLabsAnswer`: a 401 or
    403 into the :class:`ProviderRefusalError` the wire sends the caller
    verbatim, carrying the server's code for the refusal; any other status into
    a :class:`ProviderStatusError` the caller routes on.
    """

    __slots__ = ("_credential", "_sdk")
    _credential: ElevenLabsCredential
    _sdk: LazySdk[ElevenLabs]

    def __new__(
        cls,
        *,
        # Absent: read ELEVENLABS_API_KEY now. Never left to the SDK, whose own
        # default is read when its module is imported, before voxd loads keys.
        api_key: str | None = None,
        # A test's stand-in; absent, the real client is built lazily.
        sdk: ElevenLabs | None = None,
    ) -> Self:
        """Create an eleven labs client."""
        self = super().__new__(cls)
        self._credential = ElevenLabsCredential(api_key, injected_sdk=sdk is not None)
        # RequestError, not TransportError: httpx raises DecodingError and
        # TooManyRedirects outside TransportError, and the SDK lets both escape.
        self._sdk = LazySdk(self._new_sdk, transport=httpx.RequestError, sdk=sdk)
        return self

    @property
    def catalog_scope(self) -> bytes | None:
        """Identify the captured key without exposing it to the catalog index."""
        return self._credential.catalog_scope

    def call[R](self, request: Callable[[ElevenLabs], R]) -> R:
        """Run *request* against the SDK, building the SDK on first use.

        A bundle the build cannot load raises ``CaBundleError``; a key holding a
        character no header may carry raises ``MalformedApiKeyError``. The SDK lets
        httpx's errors escape raw; they leave here translated by
        :class:`~punt_vox.daemon.providers.transport_faults.TransportFaults` -- a
        ``CaBundleError`` or ``ProviderConfigError`` (permanent) or a
        ``ProviderTransportError`` (transient). A 401 or 403 -- the server
        refused the credentials -- becomes ``ProviderRefusalError``, a
        ``ProviderAuthError``; any other answered failure becomes
        ``ProviderStatusError``, carrying the status and the server's message.
        So does an answer the SDK cannot parse into its response model.

        Raises:
            CaBundleError: If TLS certificates cannot be loaded or validated.
            ProviderConfigError: If the API key, request headers, proxy, or base URL are
                invalid.
            ProviderUnavailableError: If no API key is available.
            ProviderAuthError: If the provider rejects the credentials.
            ProviderStatusError: If the provider returns an error or an unparseable
                answer.
            ProviderTransportError: If a connection, timeout, or stream failure
                interrupts the request.
        """
        try:
            return self._sdk.call(request)
        except ApiError as exc:
            raise ElevenLabsAnswer(exc.status_code, exc.body).error() from exc
        except ParsingError as exc:
            raise ElevenLabsAnswer(exc.status_code, exc.body).off_schema() from exc

    def stream_to(
        self, target: Path, open_stream: Callable[[ElevenLabs], Iterable[bytes]]
    ) -> int:
        """Drain the stream *open_stream* starts into *target*, all or nothing.

        The SDK's ``stream()`` is lazy: the request goes out, and every failure
        arrives, only as chunks are pulled -- so the whole drain runs inside the
        translation, not just the call that returns the generator.

        Raises:
            CaBundleError: If TLS certificates cannot be loaded or validated.
            ProviderConfigError: If the API key, request headers, proxy, or base URL are
                invalid.
            ProviderUnavailableError: If no API key is available.
            ProviderAuthError: If the provider rejects the credentials.
            ProviderStatusError: If the provider returns an error or an unparseable
                answer.
            ProviderTransportError: If a connection, timeout, or stream failure
                interrupts the request.
            OSError: If the target cannot be written.
        """
        return self.call(lambda sdk: write_stream(open_stream(sdk), target))

    def key_check(self) -> HealthCheck:
        """Report whether this client has an API key it can send."""
        return self._credential.key_check()

    def subscription_check(self) -> HealthCheck:
        """Report the account's subscription tier and character usage."""
        required = True
        try:
            sub = self.call(lambda sdk: sdk.user.subscription.get())
        except ProviderRefusalError as exc:
            # A coded refusal is not always the key: a key scoped away from
            # this endpoint, or an exhausted quota, still speaks.
            verdict = "API key rejected" if exc.reason is None else "refused"
            reason = f"{verdict} ({exc.answer})"
            # A key lacking only this endpoint's scope was authenticated.
            required = exc.reason != "missing_permissions"
        except ProviderStatusError as exc:
            reason = exc.reason
        except TRANSPORT_ERRORS as exc:
            reason = str(exc)
        else:
            return HealthCheck(
                passed=True,
                message=(
                    f"ElevenLabs subscription: {sub.tier} "
                    f"({sub.character_count:,}/{sub.character_limit:,} chars)"
                ),
            )
        return HealthCheck(
            passed=False,
            message=f"ElevenLabs subscription: {reason}",
            required=required,
        )

    def _new_sdk(self) -> ElevenLabs:
        """Construct the SDK client with the key this client was built with.

        The key is checked here, at the first use, not at construction: voxd
        builds the music client at boot, and a malformed key in ``keys.env``
        must fail the request that sends it -- by name -- not stop the daemon.

        Raises:
            MalformedApiKeyError: The key cannot be sent as a header value.
            ProviderUnavailableError: No key was set when this client was
                built; a request without one would only be refused.
        """
        return ElevenLabs(api_key=self._credential.require_key())
