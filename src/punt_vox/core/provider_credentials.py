"""One home for "can this provider run here".

This module owns the question, so no caller keeps its own partial table of
providers and key variables: separate copies cover different subsets of the
five providers and drift apart. Its answers reach the daemon gate
(:meth:`ProviderCredentials.require`), the status/enable proposal path
(:meth:`report_all`, :meth:`preferred`), the ``keys.env`` writer
(:data:`PROVIDER_KEY_NAMES`), and the per-call key injection in
``daemon/api_key_env.py`` (:data:`PROVIDER_KEY_VARS`, from
:meth:`api_key_env_vars`, read
through ``ApiKeyEnv``) through one object.

The per-provider requirement is behaviour, not a row in a table --
an API key for two providers, an AWS credential chain for one, an
executable on ``PATH`` for two -- so it dispatches on the provider
rather than branching on its name (PY-OO-6, ``oo.md`` "polymorphism
over conditionals"). Adding a provider is one entry in the dispatch
map plus one requirement instance; nothing forks.

The concrete requirement types live in
:mod:`punt_vox.core.provider_credential_requirements` to keep this module
under the PY-OO-2 class-per-module limit; the Protocol they satisfy is
declared here alongside the facade that consumes them.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from types import MappingProxyType
from typing import Final, Protocol, Self, final, runtime_checkable

from punt_vox.core.provider_credential_requirements import (
    ApiKeyRequirement,
    AwsRequirement,
    BinaryRequirement,
)
from punt_vox.core.types.provider import ProviderReadiness
from punt_vox.core.types.provider_errors import ProviderUnavailableError

__all__ = [
    "PROVIDER_KEY_NAMES",
    "PROVIDER_KEY_VARS",
    "SEARCH_KEY_NAME",
    "ProviderCredentials",
]


# The fixed preference order for :meth:`ProviderCredentials.preferred`.
# elevenlabs first (highest voice quality), then openai, then polly,
# then the platform binaries. A ``TTS_PROVIDER`` env var that names a
# ready provider still wins -- this is only the fallback order.
_PREFERRED_ORDER: tuple[str, ...] = ("elevenlabs", "openai", "polly", "say", "espeak")


# The AWS credential-chain variables whose values are sent in request headers.
_AWS_HEADER_VARS: frozenset[str] = frozenset({"AWS_ACCESS_KEY_ID", "AWS_SESSION_TOKEN"})


@runtime_checkable
class CredentialRequirement(Protocol):
    """The check one provider's credentials must pass to be considered ready.

    ``satisfied`` answers cheaply (an env-var read, a botocore chain
    probe with no network, a ``PATH`` lookup) and never raises: an
    exception here would turn a routine readiness check into a fault.
    ``unmet_message`` is the caller-facing sentence when it does not,
    naming the variable(s) or the binary but never a filesystem path
    (message text is user-visible; ``keys.env`` lives under ``$HOME``).
    """

    def satisfied(self) -> bool:
        """Return True when the credential is present for this provider."""
        ...

    def unmet_message(self, provider: str) -> str:
        """Return the message reported when the credential is missing."""
        ...


@final
class ProviderCredentials:
    """The daemon-side answer to "can this provider run here".

    Owns the per-provider :class:`CredentialRequirement` dispatch and
    exposes three entry points that answer from the same code:
    :meth:`require` for the resolution gate,
    :meth:`report` / :meth:`report_all` for the status/doctor surface,
    and :meth:`preferred` for the enable proposal. Status cannot drift
    from behaviour, and enable cannot propose a provider the daemon
    would refuse: they are one function, called three ways.
    """

    __slots__ = ("_requirements",)
    _requirements: dict[str, CredentialRequirement]

    def __new__(
        cls, requirements: dict[str, CredentialRequirement] | None = None
    ) -> Self:
        """Create a provider credentials."""
        self = super().__new__(cls)
        self._requirements = (
            dict(requirements) if requirements is not None else _default_requirements()
        )
        return self

    @property
    def providers(self) -> tuple[str, ...]:
        """Return the fixed preference order of known providers.

        The tuple is the same order :meth:`preferred` walks and the
        one :meth:`report_all` returns, so a caller iterating for
        display sees providers in a stable, meaningful sequence
        (highest-quality cloud first, platform binaries last).
        """
        return _PREFERRED_ORDER

    def require(self, provider: str) -> None:
        """Raise :class:`ProviderUnavailableError` when *provider* is not ready.

        The daemon's resolution gate. A provider name the daemon does
        not know still passes through -- ``ProviderRegistry.get``
        raises its own ``ValueError('Unknown provider ...')`` with the
        available names, and duplicating that verdict here would be
        two answers to one question. This method only guards the
        provider-is-known-but-uncredentialed case (F2).

        Raises:
            ProviderUnavailableError: If a known provider's requirements are not
                satisfied.
        """
        requirement = self._requirements.get(provider)
        if requirement is None:
            return
        if requirement.satisfied():
            return
        raise ProviderUnavailableError.missing(provider, requirement)

    def report(self, provider: str) -> ProviderReadiness:
        """Return *provider*'s readiness without raising.

        The status/doctor surface's per-provider answer. An unknown
        provider name reports ``reason="unknown_provider"`` with an
        empty ``detail`` -- the caller (status or doctor) chooses how
        to render it; nothing here formats the "Available: ..." list
        that ``ProviderRegistry.get`` owns.
        """
        requirement = self._requirements.get(provider)
        if requirement is None:
            return ProviderReadiness(
                name=provider, ready=False, reason="unknown_provider", detail=""
            )
        if requirement.satisfied():
            return ProviderReadiness(name=provider, ready=True, reason="ok", detail="")
        return ProviderReadiness(
            name=provider,
            ready=False,
            reason="no_credentials",
            detail=requirement.unmet_message(provider),
        )

    def report_all(self) -> tuple[ProviderReadiness, ...]:
        """Return every known provider's verdict, in preference order."""
        return tuple(self.report(name) for name in _PREFERRED_ORDER)

    def api_key_env_vars(self) -> dict[str, str]:
        """Return ``provider -> env-var`` for every API-key-authenticated provider.

        The one place :mod:`punt_vox.daemon.synthesis`' per-call
        ``api_key`` context reaches for its provider-to-env-var map,
        so the readiness gate and the env-injection helper cannot
        list different variables for the same provider. Adding an
        API-key provider is one entry in :func:`_default_requirements`;
        this method finds it automatically.
        """
        return {
            name: req.env_var
            for name, req in self._requirements.items()
            if isinstance(req, ApiKeyRequirement)
        }

    def header_carried_env_vars(self) -> frozenset[str]:
        """Return the ``keys.env`` names whose values travel as HTTP header content.

        Every API-key requirement's variable, plus the SigV4 access key id
        (inside the ``Authorization`` header) and the session token
        (``X-Amz-Security-Token``). Derived from the requirement map, so a new
        API-key provider is covered the moment it is registered. The AWS secret
        key signs requests but is never sent; the profile, region, and provider
        name are settings, not header values.
        """
        api_keys = (
            req.env_var
            for req in self._requirements.values()
            if isinstance(req, ApiKeyRequirement)
        )
        return frozenset(api_keys) | _AWS_HEADER_VARS

    def preferred(self, excluding: frozenset[str] = frozenset()) -> str | None:
        """Return the provider a fresh repo should adopt, or ``None`` if none.

        *excluding* names providers a live check found unusable despite a
        satisfied local requirement, so the proposal skips them.

        The proposal answered here reaches clients through the
        ``provider_status`` wire op;
        ``vox enable`` uses it in §3.8. Reading ``TTS_PROVIDER`` here
        is not a run-time override of state -- it is an input to a
        proposal a human will see written into ``vox.md``, which is
        the distinction the whole design turns on (§3.3).
        """
        # TTS_PROVIDER wins only when it names a provider that is
        # actually ready; otherwise we walk the fixed order rather
        # than proposing a value that will refuse on first use.
        env = os.environ.get("TTS_PROVIDER", "").strip().lower()
        candidates = (env, *_PREFERRED_ORDER) if env else _PREFERRED_ORDER
        for name in candidates:
            requirement = self._requirements.get(name)
            if name not in excluding and requirement and requirement.satisfied():
                return name
        return None


def _default_requirements() -> dict[str, CredentialRequirement]:
    """Return the fixed per-provider requirement map.

    Kept as a private module-level constructor rather than a class
    attribute so tests can substitute a bespoke dispatch by passing
    ``requirements=`` to :class:`ProviderCredentials` without
    monkey-patching module state.
    """
    return {
        "elevenlabs": ApiKeyRequirement("ELEVENLABS_API_KEY"),
        "openai": ApiKeyRequirement("OPENAI_API_KEY"),
        "polly": AwsRequirement(),
        "say": BinaryRequirement("say"),
        "espeak": BinaryRequirement("espeak-ng", "espeak"),
    }


# The web-search key the voice call's search tool reads. It is a daemon key like
# the provider keys, but it is no TTS provider's and never selects one.
SEARCH_KEY_NAME: str = "EXA_API_KEY"

# provider -> the variable it reads its API key from, for every API-key provider.
# Derived from the requirement dispatch, so the readiness gate, per-call key
# injection and the music client cannot name different variables for a provider.
PROVIDER_KEY_VARS: Final[Mapping[str, str]] = MappingProxyType(
    ProviderCredentials().api_key_env_vars()
)

# The names ``vox daemon install`` may snapshot into ``keys.env`` and voxd
# loads at startup. Derived from the same requirement dispatch that answers
# the gate and the status probe, so ``keys.env`` cannot list a variable
# no requirement reads or omit one that does: every header-carried value
# (the API keys plus the AWS access key id and session token), then the rest
# of the AWS chain boto3 can pick up (:class:`AwsRequirement` consults the
# whole chain rather than one variable). ``TTS_PROVIDER`` is an input to
# :meth:`ProviderCredentials.preferred` -- it can propose, never override at
# run time.
PROVIDER_KEY_NAMES: frozenset[str] = ProviderCredentials().header_carried_env_vars() | {
    SEARCH_KEY_NAME,
    "AWS_PROFILE",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_DEFAULT_REGION",
    "TTS_PROVIDER",
}
