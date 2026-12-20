"""An API key checked before it can reach an HTTP header.

A key pasted with a trailing newline -- the usual shape of a ``keys.env`` line
or a ``--api-key-file`` read -- is a header value httpx refuses to send, and
httpx's refusal quotes the value. A key pasted from rich text can carry a
non-breaking space, a zero-width space, or a smart quote instead; httpx encodes
header values as ASCII, and the ``UnicodeEncodeError`` it raises carries the
whole value in its repr. Checking the key where it enters voxd turns both into
a :class:`MalformedApiKeyError` that names where the key came from and never
the key.
"""

from __future__ import annotations

from typing import Self, final

from punt_vox.core.provider_credential_requirements import ApiKeyRequirement
from punt_vox.core.provider_credentials import ProviderCredentials
from punt_vox.core.types.caller_errors import ProviderConfigError
from punt_vox.core.types.provider_errors import ProviderUnavailableError
from punt_vox.core.types.provider_protocols import HealthCheck

__all__ = ["ApiKeyCheck", "MalformedApiKeyError"]


class MalformedApiKeyError(ProviderConfigError):
    """An API key holds a character no HTTP header may carry, or edge whitespace.

    A :class:`ProviderConfigError`, so it is permanent everywhere one is -- the
    wire sends it verbatim, music stops filling, a call ends -- and its message
    names the key's source, never its value.
    """


@final
class ApiKeyCheck:
    """Reject a key from one source when it cannot go in a header as it is."""

    __slots__ = ("_source",)
    # What a message calls the key: the variable it was read from, or the wire
    # field it arrived in.
    _source: str

    def __new__(cls, source: str) -> Self:
        """Create an api key check."""
        self = super().__new__(cls)
        self._source = source
        return self

    @classmethod
    def for_provider(cls, provider: str) -> Self:
        """Return the check for *provider*'s key variable, as the readiness gate.

        names it -- the one place a provider's key variable is spelled.
        """
        return cls(ProviderCredentials().api_key_env_vars()[provider])

    @property
    def source(self) -> str:
        """Return where the key comes from: a variable name, or a wire field."""
        return self._source

    def require(
        self, key: str | None
    ) -> str | None:  # None passes: a missing key is the readiness gate's verdict
        """Return *key* unchanged, or raise when it cannot go in a header.

        Raises:
            MalformedApiKeyError: *key* is not printable ASCII, or has leading
                or trailing whitespace.
        """
        return None if key is None else self._checked(key)

    def require_set(self, key: str | None, provider: str) -> str:
        """Return *key* checked, or raise when there is no key to send.

        For an SDK factory holding the key its client was built with: handed
        no key, an SDK falls back to the environment as it is at that moment,
        which can hold another request's key. An empty key counts as none.

        Raises:
            ProviderUnavailableError: *key* is None or empty -- *provider* has no key.
            MalformedApiKeyError: *key* cannot go in a header.
        """
        if not key:
            raise ProviderUnavailableError.missing(
                provider, ApiKeyRequirement(self._source)
            )
        return self._checked(key)

    def report(self, label: str, key: str | None) -> HealthCheck:
        """Return *label*'s API-key health line: absent, malformed, or set.

        *label* names the provider as a person reads it ("ElevenLabs").
        """
        prefix = f"{label} API key"
        if not key:
            return HealthCheck(
                passed=False, message=f"{prefix}: not set (export {self._source})"
            )
        if self.is_malformed(key):
            return HealthCheck(passed=False, message=f"{prefix}: {self._reason()}")
        return HealthCheck(passed=True, message=f"{prefix}: set")

    @staticmethod
    def is_malformed(key: str) -> bool:
        """Return whether *key* cannot be sent as an HTTP header value as it is.

        Printable ASCII (0x20-0x7E) is the whole of what httpx will encode.
        Edge whitespace is in that range but is never part of a real key: it
        is the paste or the file read, and the server would reject the key.
        """
        return not (key.isascii() and key.isprintable()) or key != key.strip()

    def _checked(self, key: str) -> str:
        """Return *key*, or raise when it cannot go in a header as it is."""
        if self.is_malformed(key):
            raise MalformedApiKeyError(self._reason())
        return key

    def _reason(self) -> str:
        """Say what is wrong with the key, naming its source and never its value."""
        return (
            f"{self._source} contains a character no HTTP header may carry "
            "(whitespace, a newline, or a non-ASCII character)"
        )
