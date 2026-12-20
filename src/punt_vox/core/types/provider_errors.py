"""Typed errors raised at the daemon's provider-resolution boundary.

Distinct from :mod:`punt_vox.core.types.synthesis_errors` (client-side
state errors like ``ProviderNotConfiguredError``) and from
:mod:`punt_vox.core.types.errors` (long-standing shared errors like
``VoiceNotFoundError`` and ``ConfigValueError``) so each module stays
under PY-OO-2's class-per-module limit and each concern lives with
its own kin. This file houses the two errors the daemon raises when
state names a provider it cannot honour: :class:`ProviderUnavailableError`
for missing credentials (F2), :class:`ProviderAuthError` for a
credential the provider rejects on the wire (F3).

Both are :class:`ValueError` subclasses so ``WireReply.reject_or_fault``
routes them through ``error()`` (message verbatim) rather than
``fault()`` (which launders every exception to ``"operation failed"``).
The design's whole promise is that a diagnosable failure crosses to
the caller unchanged; making them anything other than :class:`ValueError`
subclasses breaks that promise.
"""

from __future__ import annotations

from typing import Protocol, Self

__all__ = [
    "ProviderAuthError",
    "ProviderUnavailableError",
    "UnknownProviderError",
]


class UnmetCredential(Protocol):
    """A provider's credential requirement that voxd does not meet."""

    def unmet_message(self, provider: str) -> str:
        """Return the sentence naming what *provider* lacks and how to fix it."""
        ...


class ProviderUnavailableError(ValueError):
    """Raised when state names a provider voxd has no credentials for.

    The daemon-owned failure the design's §3.5 defines: state says
    ``polly`` but voxd has no AWS credentials, state says
    ``elevenlabs`` but no ``ELEVENLABS_API_KEY``. "Your state names a
    provider this daemon cannot run" is a rejected request, not a
    daemon malfunction, so the taxonomy is already right -- the
    change is to raise this type and stop swallowing it in a broad
    ``except Exception``.

    Built with :meth:`missing`, which passes the F2 sentence to the
    :class:`ValueError` constructor, so ``str(exc)`` is that sentence and
    the provider name rides alongside it as a property.
    """

    _provider_name: str

    @classmethod
    def missing(cls, provider: str, requirement: UnmetCredential) -> Self:
        """Build the error for *provider*, which does not meet *requirement*."""
        error = cls(requirement.unmet_message(provider))
        error._provider_name = provider
        return error

    def __repr__(self) -> str:
        """Return the provider and the detail this error was built from."""
        name = type(self).__name__
        return f"{name}({self._provider_name!r}, detail={str(self)!r})"

    @property
    def provider_name(self) -> str:
        """Return the provider name whose credentials were missing."""
        return self._provider_name


class ProviderAuthError(ValueError):
    """Raised when the provider's own credentials are rejected on the wire.

    The F3 failure. Distinct from :class:`ProviderUnavailableError`:
    credentials are *present* -- the readiness check passed -- but
    the provider rejected them at synthesis (a revoked key, an
    expired token, a wrong AWS account). Not catchable at resolution
    without a network round trip per request, so it lands here at
    the SDK boundary and crosses the wire as a rejection with the
    provider name and the HTTP status the SDK reported.

    Built with :meth:`rejected`, which renders the F3 sentence into the
    :class:`ValueError` constructor, so ``str(exc)`` is that sentence.
    """

    _provider_name: str
    _status_code: int | None  # None: the SDK reported no HTTP status.

    @classmethod
    def rejected(cls, provider: str, status_code: int | None = None) -> Self:
        """Build the error for *provider*, with the HTTP status the SDK reported."""
        status = "" if status_code is None else f" (HTTP {status_code})"
        return cls._worded(
            provider,
            status_code,
            f"provider {provider!r} rejected the credentials{status}; run `vox doctor`",
        )

    @classmethod
    def _worded(cls, provider: str, status_code: int | None, message: str) -> Self:
        """Build the error with *message* as its text; subclasses word their own."""
        error = cls(message)
        error._provider_name = provider
        error._status_code = status_code
        return error

    def __repr__(self) -> str:
        """Return the provider and status this error was built from."""
        name = type(self).__name__
        return f"{name}({self._provider_name!r}, status_code={self._status_code!r})"

    @property
    def provider_name(self) -> str:
        """Return the provider name whose credentials were rejected."""
        return self._provider_name

    @property
    def status_code(self) -> int | None:
        """Return the SDK-reported HTTP status, or ``None`` when the SDK gave none."""
        return self._status_code


class UnknownProviderError(ValueError):
    """Raised when state names a provider the registry has no factory for.

    The F4 failure. A hand-edited ``vox.md`` naming ``provider: ploly``
    reaches the daemon (``mic:provider`` cannot produce it -- the
    ``Literal`` schema narrows it -- but the file can). Distinct from
    :class:`ProviderUnavailableError` (F2, credentials missing) and
    :class:`ProviderAuthError` (F3, credentials present but rejected):
    F4 is a lookup miss on a name the daemon does not know at all.

    Kept typed rather than plain :class:`ValueError` so the synthesize
    handler can catch it alongside the other diagnosable rejections
    without widening its net to every ``ValueError`` -- widening would
    swallow genuine daemon-side bugs (an internal invariant violation
    that happens to raise a bare ``ValueError``) and report them as
    caller-side rejections. The typed tuple is the discriminator.

    Built with :meth:`unknown`, which renders the F4 sentence into the
    :class:`ValueError` constructor, so ``str(exc)`` is that sentence.
    """

    _provider_name: str
    _available: tuple[str, ...]

    @classmethod
    def unknown(cls, provider: str, available: list[str]) -> Self:
        """Build the error for *provider*, listing the *available* provider names."""
        # Tuple-copy so a caller mutating the original list after
        # raising cannot change ``str(exc)`` or ``exc.available``.
        names = tuple(available)
        error = cls(f"Unknown provider {provider!r}. Available: {', '.join(names)}")
        error._provider_name = provider
        error._available = names
        return error

    def __repr__(self) -> str:
        """Return the builder call that makes this error."""
        name = type(self).__name__
        return f"{name}.unknown({self._provider_name!r}, {list(self._available)!r})"

    @property
    def provider_name(self) -> str:
        """Return the provider name the registry did not know."""
        return self._provider_name

    @property
    def available(self) -> list[str]:
        """Return a copy of the registered provider names."""
        return list(self._available)
