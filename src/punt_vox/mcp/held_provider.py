"""The provider voxd holds for this repo, and whether it is ready to speak."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from websockets.exceptions import WebSocketException

from punt_vox.core import dirs
from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.types.provider import ProviderReadiness
from punt_vox.core.types.voice_request import SelectionRequest

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.client.sync_protocol import SyncClient
    from punt_vox.core.types.voice_selection import VoiceSelection

__all__ = ["HeldProvider"]

# The daemon-transport faults reported inside the reply rather than letting them
# cross the ``mic:status`` boundary as a raised tool error.
_DAEMON_FAULTS = (VoxdConnectionError, VoxdProtocolError, WebSocketException, OSError)

# What the status shows for the choice when voxd holds none or cannot be asked.
_NO_CHOICE: dict[str, object] = {"provider": None, "model": None, "voice": None}


@final
class HeldProvider:
    """Report the provider, model and voice voxd would speak with, and its readiness.

    The daemon holds the choice, so this asks it: the same answer a ``select_voice``
    read gives. The client is reached through a call-time provider so a server that
    replaces its daemon client is honoured on the next call.
    """

    __slots__ = ("_client", "_directory")

    _client: Callable[[], SyncClient]
    _directory: Path

    def __new__(cls, client: Callable[[], SyncClient], directory: Path) -> Self:
        """Ask the daemon *client* builds for the choice of *directory*'s repo."""
        self = super().__new__(cls)
        self._client = client
        self._directory = directory
        return self

    def report(self) -> dict[str, object]:
        """Return ``provider``, ``model``, ``voice`` and ``provider_status`` fields.

        The three choice fields are ``None`` when voxd holds none or cannot be
        asked. ``provider_status`` is a distinct
        :attr:`ProviderReadiness.reason` from the closed
        :data:`~punt_vox.core.types.provider.ProviderStatusReason` set (whose
        enumeration comment lists which code path produces each value):

        * ``voxd_unavailable`` -- voxd cannot be reached, for the choice or for
          the provider's readiness. Mirrors :meth:`MusicStateView.unavailable`.
        * ``unconfigured`` -- voxd answered that no provider is usable; the
          block carries its message.
        * ``ok`` / ``no_credentials`` / ``unknown_provider`` -- built by the
          daemon in :meth:`ProviderCredentials.report` and carried through
          :class:`~punt_vox.core.types.provider.ProviderStatusPayload`
          verbatim. The daemon owns the verdict; this picks out the row for the
          held provider.
        """
        held = self._held()
        if isinstance(held, str):
            unavailable = ProviderReadiness(
                name="", ready=False, reason="voxd_unavailable", detail=held
            )
            return {**_NO_CHOICE, "provider_status": unavailable.to_dict()}
        choice = _NO_CHOICE if held.triple is None else held.triple.to_record()
        return {**choice, "provider_status": self._readiness(held).to_dict()}

    def _held(self) -> VoiceSelection | str:
        """Return the choice voxd holds for this repo, or the fault's text."""
        try:
            root = dirs.find_repo_root(self._directory)
            return self._client().select_voice(
                SelectionRequest(repo=None if root is None else str(root))
            )
        except _DAEMON_FAULTS as exc:
            return str(exc)

    def _readiness(self, held: VoiceSelection) -> ProviderReadiness:
        """Return the readiness block for what voxd answered."""
        if held.triple is None:
            return ProviderReadiness(
                name="", ready=False, reason="unconfigured", detail=held.message
            )
        provider = held.triple.provider
        try:
            payload = self._client().provider_status(provider)
        except _DAEMON_FAULTS as exc:
            return ProviderReadiness(
                name=provider, ready=False, reason="voxd_unavailable", detail=str(exc)
            )
        row = payload.find(provider)
        if row is None:
            # ``ProviderStatusHandler`` returns a one-row list for a named
            # request, so a missing row is a daemon-side protocol bug rather
            # than a routine outcome -- honest to report, not to fabricate.
            return ProviderReadiness(
                name=provider,
                ready=False,
                reason="voxd_unavailable",
                detail=f"daemon returned no provider_status row for {provider!r}",
            )
        return row
