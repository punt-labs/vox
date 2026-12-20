"""The three switch tools: ``mic:model``, ``mic:provider``, ``mic:voice``.

One tool per concern, each with the same ``dispatch(name?)`` shape: name
absent lists what is available and marks the current selection; name present
writes to the session (and to ``.punt-labs/vox/vox.md``) and returns
``{"<concern>": "<resolved-name>"}``. The tools hold their own factories
rather than force a shared base to own every collaborator.

Held apart from ``server.py`` so it stays under the module-size and class-count
thresholds. The tools are wired into ``mcp`` in ``server.py``.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.cascade import Cascade, RosterError
from punt_vox.core.config_writer import ConfigWriter
from punt_vox.core.models import MODEL_TABLE, resolve_model
from punt_vox.core.types.provider_names import PROVIDER_NAMES, ProviderName
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.synthesis_errors import ProviderNotConfiguredError
from punt_vox.core.voice_roster import VoiceRoster
from punt_vox.core.voice_target import VoiceTarget

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.client.sync import VoxClientSync
    from punt_vox.mcp.session_config import SessionConfig

__all__ = [
    "ModelTool",
    "ProviderTool",
    "VoiceTool",
]

logger = logging.getLogger(__name__)


def _error(message: str) -> str:
    """Return a JSON error string -- the tools never raise across their boundary."""
    return json.dumps({"error": message})


@final
class ModelTool:
    """List or set the TTS model for the current provider (``mic:model``).

    ``dispatch(None)`` returns ``{"available", "current"}`` for the current
    session provider -- a modelless provider still lists (``available`` is
    ``[]``), never errors. ``dispatch("<name>")`` resolves shorthand via
    :func:`resolve_model`, writes to the session and to
    ``.punt-labs/vox/vox.md`` alongside a cascaded voice default (first from
    the current provider's roster), and returns
    ``{"model": "<full-name>", "voice": "<first-voice>"}``. A write against a
    modelless provider returns an ``{"error": ...}`` envelope. A filesystem
    or config fault at refresh or write returns an ``{"error": ...}`` envelope
    through :class:`ConfigWriter` -- the tool never raises across the MCP
    boundary.
    """

    __slots__ = ("_client_factory", "_config", "_session_provider")
    _session_provider: Callable[[], SessionConfig]
    _config: ConfigWriter
    _client_factory: Callable[[], VoxClientSync]

    def __new__(
        cls,
        session_provider: Callable[[], SessionConfig],
        config_dir_finder: Callable[[], Path],
        client_factory: Callable[[], VoxClientSync],
    ) -> Self:
        """Create a model tool."""
        self = super().__new__(cls)
        self._session_provider = session_provider
        self._config = ConfigWriter(config_dir_finder)
        self._client_factory = client_factory
        return self

    def dispatch(self, name: str | None = None) -> str:
        """List available models (no arg) or set the session model (name given).

        On set, the cascade rule fires: writes the new model AND writes voice
        = first from the current provider's roster, in one atomic write_fields
        call. Setting model always resets voice to the first of the roster --
        deterministic default under the shared cascade rule.

        Args:
            name: The full name (``eleven_v3``) or a shorthand (``v3``, ``flash``,
                ``turbo``, ``multilingual`` -- elevenlabs only). Absent, the
                list is returned instead.

        Returns:
            JSON string. No arg: ``{"available": [...], "current": "..."}`` for
            the current session provider (``available`` may be ``[]`` for a
            modelless provider, ``current`` may be ``null``). Name given:
            ``{"model": "<resolved-full-name>", "voice": "<first-voice>"}``.
            On an unknown name or a modelless provider: ``{"error": "..."}``.
            A daemon fault on the voice-roster fetch, or a filesystem/config
            fault at refresh or write, returns an ``{"error": ...}`` envelope.
        """
        session = self._session_provider()
        err = self._config.refresh(session)
        if err is not None:
            return err
        if name is None:
            return ModelTool._list(session)
        provider = session.provider
        if not provider:
            # Listing needs no provider; setting requires a valid model roster.
            return _error(str(ProviderNotConfiguredError.for_mcp()))
        return self._set(session, provider, name)

    @staticmethod
    def _list(session: SessionConfig) -> str:
        """Return the provider's models and the current one; none without one."""
        provider = session.provider
        available = list(MODEL_TABLE.available(provider)) if provider else []
        return json.dumps({"available": available, "current": session.model})

    def _set(self, session: SessionConfig, provider: str, name: str) -> str:
        """Resolve *name*, then write it with the roster's first voice."""
        try:
            resolved = resolve_model(name, provider)
        except ValueError as exc:
            return _error(str(exc))

        voice_default = Cascade.fetch_first_voice(
            self._client_factory(), VoiceTarget(provider, resolved)
        )
        if isinstance(voice_default, RosterError):
            return _error(voice_default.message)

        written = self._config.write_fields({"model": resolved, "voice": voice_default})
        if written.error is None:
            ModelTool._adopt(session, resolved, voice_default)
        return written.reply({"model": resolved, "voice": voice_default})

    @staticmethod
    def _adopt(session: SessionConfig, model: str, voice: str) -> None:
        """Mirror a written model change in the session; an empty voice is unset."""
        session.model = model
        session.voice = voice or None


@final
class ProviderTool:
    """List or set the TTS provider (``mic:provider``).

    ``dispatch(None)`` returns the closed provider enum plus the current
    selection; ``dispatch("<name>")`` writes to the session and to
    ``.punt-labs/vox/vox.md`` alongside cascaded model and voice defaults
    (first from the new provider's lists). The ``Literal`` schema (§3.2)
    means FastMCP rejects an unknown name at the tool boundary before this
    handler runs. A filesystem or config fault at refresh or write, or a
    daemon fault on the voice-roster fetch, returns an ``{"error": ...}``
    envelope.
    """

    __slots__ = ("_client_factory", "_config", "_session_provider")
    _session_provider: Callable[[], SessionConfig]
    _config: ConfigWriter
    _client_factory: Callable[[], VoxClientSync]

    def __new__(
        cls,
        session_provider: Callable[[], SessionConfig],
        config_dir_finder: Callable[[], Path],
        client_factory: Callable[[], VoxClientSync],
    ) -> Self:
        """Create a provider tool."""
        self = super().__new__(cls)
        self._session_provider = session_provider
        self._config = ConfigWriter(config_dir_finder)
        self._client_factory = client_factory
        return self

    def dispatch(self, name: ProviderName | None = None) -> str:
        """List providers (no arg) or set the session provider (name given).

        On a genuine change, the cascade rule fires: writes provider + model
        = first from ``MODEL_TABLE.available(name)`` (empty for modelless) +
        voice = first from the new provider's roster, all in one atomic
        write_fields call. A re-publish of the same provider is a no-op --
        no disk write, no roster fetch.

        Args:
            name: One of ``elevenlabs``, ``openai``, ``polly``, ``say``,
                ``espeak``. Absent, the list is returned instead.

        Returns:
            JSON string. No arg: ``{"available": [...], "current": "..."}``
            (``current`` may be ``null`` when nothing has been set yet).
            Name given, no-op: ``{"provider": "<name>"}``. Name given,
            genuine change: ``{"provider": "<name>", "model": "<first-or-
            empty>", "voice": "<first-or-empty>"}``. A daemon fault on the
            voice-roster fetch, or a filesystem/config fault at refresh or
            write: ``{"error": "..."}``.
        """
        session = self._session_provider()
        err = self._config.refresh(session)
        if err is not None:
            return err

        if name is None:
            return json.dumps(
                {
                    "available": list(PROVIDER_NAMES),
                    "current": session.provider,
                }
            )

        if session.provider == name:
            return json.dumps({"provider": name})
        return self._change(session, name)

    def _change(self, session: SessionConfig, name: ProviderName) -> str:
        """Write the new provider with its cascaded model and voice defaults."""
        target = Cascade.default_target(name)
        voice_default = Cascade.fetch_first_voice(self._client_factory(), target)
        if isinstance(voice_default, RosterError):
            return _error(voice_default.message)

        updates = {
            "provider": name,
            "model": target.model_field,
            "voice": voice_default,
        }
        written = self._config.write_fields(updates)
        if written.error is None:
            ProviderTool._adopt(session, name, target, voice_default)
        return written.reply(dict(updates))

    @staticmethod
    def _adopt(
        session: SessionConfig, name: ProviderName, target: VoiceTarget, voice: str
    ) -> None:
        """Mirror a written provider change in the session; an empty voice is unset."""
        session.provider = name
        session.model = target.model
        session.voice = voice or None


@final
class VoiceTool:
    """List or set the session voice (``mic:voice``).

    ``dispatch(None)`` returns the roster for the current provider, decorated
    with featured-voice blurbs; ``dispatch("<name>")`` strips a stray leading
    ``@`` sigil via :meth:`SynthesisSpec.normalize_voice`, writes to the
    session and to ``.punt-labs/vox/vox.md``, and returns
    ``{"voice": "<normalized-name>"}``. An unknown voice, a roster fault,
    or a filesystem/config fault at refresh or write, returns
    ``{"error": ...}`` -- the tool never raises across the MCP boundary.
    """

    __slots__ = ("_client_factory", "_config", "_session_provider")
    _session_provider: Callable[[], SessionConfig]
    _config: ConfigWriter
    _client_factory: Callable[[], VoxClientSync]

    def __new__(
        cls,
        session_provider: Callable[[], SessionConfig],
        config_dir_finder: Callable[[], Path],
        client_factory: Callable[[], VoxClientSync],
    ) -> Self:
        """Create a voice tool."""
        self = super().__new__(cls)
        self._session_provider = session_provider
        self._config = ConfigWriter(config_dir_finder)
        self._client_factory = client_factory
        return self

    def dispatch(self, name: str | None = None) -> str:
        """List available voices (no arg) or set the session voice (name given).

        Args:
            name: The voice name, e.g. ``matilda``. A leading ``@`` is
                stripped. A lone ``@`` or blank is refused as an unwritable
                voice. Absent, the roster is returned instead.

        Returns:
            JSON string. No arg: ``{"provider", "current", "available",
            "featured"}``; ``featured`` carries the voice blurbs.
            Name given: ``{"voice": "<normalized-name>"}``. A daemon fault on
            the roster returns ``{"error": ...}``; a blank/lone-``@`` write
            returns ``{"error": "voice name is empty"}``; a filesystem or
            config fault at refresh or write returns ``{"error": ...}``.
        """
        session = self._session_provider()
        err = self._config.refresh(session)
        if err is not None:
            return err

        if name is None:
            return VoiceTool._list(session, self._client_factory)
        # Voice names are provider-scoped, so setting requires a provider.
        provider = session.provider
        if not provider:
            return _error(str(ProviderNotConfiguredError.for_mcp()))
        return self._set(session, VoiceTarget(provider, session.model), name)

    def _set(self, session: SessionConfig, target: VoiceTarget, name: str) -> str:
        """Check *name* against the target's roster, then write and adopt it."""
        normalized = SynthesisSpec.normalize_voice(name)
        if normalized is None:
            return _error("voice name is empty")

        error = VoiceRoster.selection_error(self._client_factory(), target, normalized)
        if error is not None:
            return _error(error)

        written = self._config.write_voice(
            normalized, VoiceRoster.selection_check(target)
        )
        if written.error is None:
            session.voice = normalized
        return written.reply({"voice": normalized})

    @staticmethod
    def _list(
        session: SessionConfig, client_factory: Callable[[], VoxClientSync]
    ) -> str:
        """Return the voice roster for the current provider, blurbs included.

        Listing needs no synthesis, so an unset provider yields an honest
        empty answer instead of a refusal -- the caller is trying to learn
        what to configure, and answering "configure something first" is
        the worst possible moment to refuse. Symmetric with ``ModelTool``'s
        list branch; a client can tell "no provider is configured" apart
        from "the provider has no voices" by checking ``provider is None``.
        A set operation (``mic:voice <name>``) does still refuse F1 in
        ``VoiceTool.dispatch`` -- writing a wrong-provider voice into
        state is the substitution the whole subsystem exists to prevent.
        """
        provider = session.provider
        roster = (
            VoiceRoster.fetch(client_factory(), VoiceTarget(provider, session.model))
            if provider
            else []
        )
        if isinstance(roster, RosterError):
            return _error(roster.message)
        return json.dumps(
            {
                "provider": provider,
                "current": session.voice,
                "available": roster,
                "featured": VoiceRoster.featured(provider, roster),
            }
        )
