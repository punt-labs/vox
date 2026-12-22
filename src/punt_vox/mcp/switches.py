"""The three switch tools: ``mic:model``, ``mic:provider``, ``mic:voice``.

Thin clients of the daemon's ``select_voice`` RPC. Name given: the tool sends
one partial request (a provider, a model or a voice) with the session's repo
root and returns the daemon's reply -- the whole triple and the result code.
Name absent: the tool reads the choice the daemon holds and lists what can be
chosen next to it. The daemon owns the cascade, the validation and the config
write; no tool here holds any of them.

Held apart from ``server.py`` so it stays under the module-size and class-count
thresholds. The tools are wired into ``mcp`` in ``server.py``.
"""

from __future__ import annotations

import json
import random
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.models import MODEL_TABLE
from punt_vox.core.types.provider_names import PROVIDER_NAMES, ProviderName
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.core.voice_target import VoiceTarget
from punt_vox.core.voices import VOICE_BLURBS

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.client.sync_protocol import SyncClient
    from punt_vox.core.types.voice_roster import FeaturedVoice

__all__ = [
    "ModelTool",
    "ProviderTool",
    "VoiceTool",
]

_REFUSED = frozenset(
    {
        SelectionResult.no_credentials,
        SelectionResult.empty_roster,
        SelectionResult.unknown_model,
        SelectionResult.unknown_voice,
        SelectionResult.nothing_usable,
    }
)


def _error(message: str) -> str:
    """Return a JSON error string -- the tools never raise across their boundary."""
    return json.dumps({"error": message})


@final
class _Exchange:
    """select_voice exchanges for the tools: send a request, show the reply."""

    __slots__ = ("_client_factory",)

    _client_factory: Callable[[], SyncClient]

    def __new__(cls, client_factory: Callable[[], SyncClient]) -> Self:
        """Exchange with the client *client_factory* builds on each call."""
        self = super().__new__(cls)
        self._client_factory = client_factory
        return self

    @staticmethod
    def request(repo: Path | None, field: str = "", name: str = "") -> SelectionRequest:
        """Return a request naming *field* as *name* (a read when *field* is empty).

        *repo* is the root of the repo the tool runs in; absent, the machine
        default is meant.
        """
        root = None if repo is None else str(repo)
        return SelectionRequest(**{field: name} if field else {}, repo=root)

    def ask(
        self,
        request: SelectionRequest,
        show: Callable[[SyncClient, VoiceSelection], str],
    ) -> str:
        """Send *request* and return what *show* makes of the daemon's reply."""
        try:
            client = self._client_factory()
            return show(client, client.select_voice(request))
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            return _error(str(exc))

    @staticmethod
    def changed(_client: SyncClient, reply: VoiceSelection) -> str:
        """Show a reply to a set request: the whole triple and the code."""
        return _Exchange._shown(reply)

    @staticmethod
    def listed(
        listing: Callable[[VoiceTriple, SyncClient], str],
    ) -> Callable[[SyncClient, VoiceSelection], str]:
        """Show a reply to a read as *listing* of the held triple.

        A refusal (nothing usable) is the reply instead of the listing.
        """

        def show(client: SyncClient, reply: VoiceSelection) -> str:
            if reply.triple is None or reply.result in _REFUSED:
                return _Exchange._shown(reply)
            return listing(reply.triple, client)

        return show

    @staticmethod
    def _shown(reply: VoiceSelection) -> str:
        """Return the reply: the triple (when held), the code, and any refusal."""
        triple = {} if reply.triple is None else reply.triple.to_record()
        body = {
            **triple,
            "result": reply.result.value,
            "reselected": reply.reselected,
            "message": reply.message,
        }
        if reply.result in _REFUSED:
            body["error"] = reply.message or f"selection refused: {reply.result.value}"
        return json.dumps(body)


@final
class ModelTool:
    """List or set the TTS model for the daemon's current provider (``mic:model``).

    ``dispatch(None)`` returns ``{"available", "current"}`` for the provider the
    daemon holds -- a modelless provider lists ``[]``. ``dispatch("<name>")``
    sends a model-only request; the daemon resolves shorthand (``v3``),
    cascades the voice and refuses a model the provider lacks.
    """

    __slots__ = ("_exchange", "_repo_root")

    _exchange: _Exchange
    _repo_root: Callable[[], Path | None]

    def __new__(
        cls,
        client_factory: Callable[[], SyncClient],
        repo_root: Callable[[], Path | None],
    ) -> Self:
        """Create a model tool."""
        self = super().__new__(cls)
        self._exchange = _Exchange(client_factory)
        self._repo_root = repo_root
        return self

    def dispatch(self, name: str | None = None) -> str:
        """List available models (no arg) or ask the daemon to select *name*.

        Args:
            name: The full name (``eleven_v3``) or a shorthand (``v3``, ``flash``,
                ``turbo``, ``multilingual`` -- elevenlabs only). Absent, the
                list is returned instead.

        Returns:
            JSON string. No arg: ``{"available": [...], "current": "..."}``.
            Name given: the daemon's reply, ``{"provider", "model", "voice",
            "result", "reselected", "message"}``, plus ``"error"`` when the
            daemon refused (``noCredentials``, ``emptyRoster``,
            ``unknownModel``, ``unknownVoice``, ``nothingUsable``). A daemon
            that cannot be reached returns ``{"error": ...}``.
        """
        if name is None:
            return self._exchange.ask(
                _Exchange.request(self._repo_root()),
                _Exchange.listed(ModelTool._listing),
            )
        return self._exchange.ask(
            _Exchange.request(self._repo_root(), "model", name), _Exchange.changed
        )

    @staticmethod
    def _listing(held: VoiceTriple, _client: SyncClient) -> str:
        return json.dumps(
            {
                "available": list(MODEL_TABLE.available(held.provider)),
                "current": held.model,
            }
        )


@final
class ProviderTool:
    """List or set the TTS provider (``mic:provider``).

    ``dispatch(None)`` returns the closed provider enum plus the provider the
    daemon holds; ``dispatch("<name>")`` sends a provider-only request and the
    daemon cascades the model and voice. The ``Literal`` schema means FastMCP
    rejects an unknown name at the tool boundary before this handler runs.
    """

    __slots__ = ("_exchange", "_repo_root")

    _exchange: _Exchange
    _repo_root: Callable[[], Path | None]

    def __new__(
        cls,
        client_factory: Callable[[], SyncClient],
        repo_root: Callable[[], Path | None],
    ) -> Self:
        """Create a provider tool."""
        self = super().__new__(cls)
        self._exchange = _Exchange(client_factory)
        self._repo_root = repo_root
        return self

    def dispatch(self, name: ProviderName | None = None) -> str:
        """List providers (no arg) or ask the daemon to select *name*.

        Args:
            name: One of ``elevenlabs``, ``openai``, ``polly``, ``say``,
                ``espeak``. Absent, the list is returned instead.

        Returns:
            JSON string. No arg: ``{"available": [...], "current": "..."}``.
            Name given: the daemon's reply, ``{"provider", "model", "voice",
            "result", "reselected", "message"}``, plus ``"error"`` when the
            daemon refused. A daemon that cannot be reached returns
            ``{"error": ...}``.
        """
        if name is None:
            return self._exchange.ask(
                _Exchange.request(self._repo_root()),
                _Exchange.listed(ProviderTool._listing),
            )
        return self._exchange.ask(
            _Exchange.request(self._repo_root(), "provider", name), _Exchange.changed
        )

    @staticmethod
    def _listing(held: VoiceTriple, _client: SyncClient) -> str:
        return json.dumps({"available": list(PROVIDER_NAMES), "current": held.provider})


@final
class VoiceTool:
    """List or set the voice of the daemon's current provider (``mic:voice``).

    ``dispatch(None)`` returns the roster for the held provider and model,
    decorated with featured-voice blurbs; ``dispatch("<name>")`` strips a stray
    leading ``@`` via :meth:`SynthesisSpec.normalize_voice` and sends a
    voice-only request.
    """

    __slots__ = ("_exchange", "_repo_root")

    _exchange: _Exchange
    _repo_root: Callable[[], Path | None]

    def __new__(
        cls,
        client_factory: Callable[[], SyncClient],
        repo_root: Callable[[], Path | None],
    ) -> Self:
        """Create a voice tool."""
        self = super().__new__(cls)
        self._exchange = _Exchange(client_factory)
        self._repo_root = repo_root
        return self

    def dispatch(self, name: str | None = None) -> str:
        """List available voices (no arg) or ask the daemon to select *name*.

        Args:
            name: The voice name, e.g. ``matilda``. A leading ``@`` is
                stripped. A lone ``@`` or blank is refused. Absent, the roster
                is returned instead.

        Returns:
            JSON string. No arg: ``{"provider", "current", "available",
            "featured"}``; ``featured`` carries the voice blurbs. Name given:
            the daemon's reply, ``{"provider", "model", "voice", "result",
            "reselected", "message"}``, plus ``"error"`` when the daemon
            refused. A blank name or a daemon that cannot be reached returns
            ``{"error": ...}``.
        """
        if name is None:
            return self._exchange.ask(
                _Exchange.request(self._repo_root()),
                _Exchange.listed(VoiceTool._listing),
            )
        voice = SynthesisSpec.normalize_voice(name)
        if voice is None:
            return _error("voice name is empty")
        return self._exchange.ask(
            _Exchange.request(self._repo_root(), "voice", voice), _Exchange.changed
        )

    @staticmethod
    def _listing(held: VoiceTriple, client: SyncClient) -> str:
        """Return the roster of the held provider and model, blurbs included."""
        roster = client.voices(VoiceTarget(held.provider, held.model or None))
        return json.dumps(
            {
                "provider": held.provider,
                "current": held.voice,
                "available": roster,
                "featured": VoiceTool._featured(held.provider, roster),
            }
        )

    @staticmethod
    def _featured(provider: str, roster: list[str]) -> list[FeaturedVoice]:
        """Sample up to six roster names that have provider-specific blurbs."""
        featured: list[FeaturedVoice] = [
            {"name": name, "blurb": blurb}
            for (prov, name), blurb in VOICE_BLURBS.items()
            if prov == provider and name in roster
        ]
        return random.sample(featured, min(6, len(featured)))
