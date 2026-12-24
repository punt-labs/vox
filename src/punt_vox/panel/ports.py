"""The structural seams the panel package depends on.

``SettingsSource`` and ``RosterClient`` are the two reads
:class:`~punt_vox.panel.state.PanelState` needs -- the config store and the
daemon's voice list. Each lets a test drive its dependent with an in-memory
fake; the concrete ``ConfigStore`` and ``VoxClientSync`` satisfy them
structurally.

The panel's REST client is the ``punt_lux.LuxClient`` facade itself, held
directly rather than fronted by a panel-local protocol -- the facade's
noun-grouped accessors (``client.scene``, ``client.callback``) are the surface,
and shimming them behind a second name would only add drift.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from punt_vox.core.voice_target import RosterClient

if TYPE_CHECKING:
    from punt_vox.client.results import SynthesizeResult
    from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest
    from punt_vox.core.types.synthesis import SynthesisSpec
    from punt_vox.core.types.voice_request import SelectionRequest
    from punt_vox.core.types.voice_selection import VoiceSelection
    from punt_vox.core.types.vox_config import VoxConfig

__all__ = [
    "HubListener",
    "PanelDaemonClient",
    "SettingsSource",
]


@runtime_checkable
class HubListener(Protocol):
    """The one live hub connection: subscribe topics, then listen with reconnect."""

    def subscribe(self, *topics: str) -> None:
        """Record the topics to (re)subscribe on every connect; call before listen."""
        ...

    async def listen(self) -> None:
        """Hold the connection open, dispatching frames, until it is stopped."""
        ...


@runtime_checkable
class SettingsSource(Protocol):
    """The config-store read :class:`~punt_vox.panel.state.PanelState` needs."""

    def read(self) -> VoxConfig:
        """Return every config field, merging the durable and ephemeral files."""
        ...


@runtime_checkable
class PanelDaemonClient(RosterClient, Protocol):
    """The daemon calls ``VoxPanelService`` needs.

    Extends :class:`RosterClient` (the roster read) with ``select_voice``, the
    one call a provider, model or voice control makes, ``session_settings``, the
    one call the notify and speak controls make, and the RPC the ▶ preview
    button uses to play a candidate voice back without selecting it.
    """

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        """Ask the daemon to write one notify or speak setting; it says what landed."""
        ...

    def select_voice(self, request: SelectionRequest) -> VoiceSelection:
        """Send a partial selection request; the reply is the whole choice."""
        ...

    def synthesize(
        self, text: str, spec: SynthesisSpec | None = None, *, once: int | None = None
    ) -> SynthesizeResult:
        """Send a synthesize request; audio plays on the daemon host."""
        ...
