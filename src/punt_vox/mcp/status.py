"""The ``mic:status`` tool: the session's settings beside the daemon's own state."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Self, final

from websockets.exceptions import WebSocketException

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.config import ConfigStore
from punt_vox.core.logging_config import log_health
from punt_vox.core.music_state_view import MusicStateView
from punt_vox.core.types.provider import ProviderReadiness
from punt_vox.core.types.synthesis_errors import ProviderNotConfiguredError
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.mcp.enablement import EnablementTool

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.client.sync import VoxClientSync
    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.mcp.session_config import SessionConfig
    from punt_vox.mcp.vibe_command import MusicPreference

__all__ = ["StatusTool"]

# The daemon-transport faults the status tool reports inside its reply rather
# than letting them cross the ``mic:status`` boundary as a raised tool error.
_DAEMON_ERRORS = (VoxdConnectionError, VoxdProtocolError, WebSocketException, OSError)


@final
class StatusTool:
    """Answer ``mic:status`` from the session and a fresh read of ``voxd``.

    Every collaborator is reached through a call-time provider, so a server
    that replaces its session, program gateway or daemon client (as the tests
    do) is honoured on the very next call.
    """

    __slots__ = ("_client", "_music_pref", "_program", "_session")

    _session: Callable[[], SessionConfig]
    _program: Callable[[], ProgramGateway]
    _client: Callable[[], VoxClientSync]
    _music_pref: Callable[[], MusicPreference]

    def __new__(
        cls,
        session: Callable[[], SessionConfig],
        program: Callable[[], ProgramGateway],
        client: Callable[[], VoxClientSync],
        music_pref: Callable[[], MusicPreference],
    ) -> Self:
        """Create the tool over call-time providers of its collaborators."""
        self = super().__new__(cls)
        self._session = session
        self._program = program
        self._client = client
        self._music_pref = music_pref
        return self

    def status(self) -> str:
        """Show current vox state (provider, voice, notify, vibe) and the Program.

        Every daemon-authoritative block -- ``program`` / ``music_mode`` from
        :class:`MusicStateView`, ``provider_status`` from the daemon's
        ``provider_status`` op -- is read fresh from ``voxd`` on every
        call, never cached server-side, so a switched provider or a stopped
        music program shows the truth on the very next status call rather
        than a stale shadow.  The ``provider_status`` block mirrors
        :meth:`MusicStateView.unavailable` when voxd is unreachable
        (``reason == "voxd_unavailable"``) and reports the F1 refusal
        inline (``reason == "unconfigured"``) when the session declares
        no provider, so a caller can learn "your notifications are
        silently failing" without first attempting a synthesis -- the one
        channel the design's §3.6 argument rests on.

        Returns:
            JSON string with the session display fields plus the daemon
            Program status, the derived ``music_mode``, the model, and the
            daemon-authoritative ``provider_status`` for the state-declared
            provider.
        """
        session = self._session()
        unreadable = session.refresh_from_config()
        payload: dict[str, object] = {
            "provider": session.provider,
            "model": session.model,
            "voice": session.voice,
            "notify": session.notify,
            "speak": session.speak,
            "vibe_mode": session.vibe_mode,
            "vibe": session.vibe,
            "vibe_tags": session.vibe_tags,
            "style": self._music_pref().style,
            "vibe_trace": VibeTraceLog.default().health(),
            "log": log_health(),
            "log_level": ConfigStore.resolve_log_level(),
            "provider_status": self._provider_block(session.provider).to_dict(),
        }
        try:
            view = MusicStateView.of(self._program().status())
        except _DAEMON_ERRORS as exc:
            view = MusicStateView.unavailable(str(exc))
        if unreadable is not None:
            payload["settings_unreadable"] = unreadable
        return json.dumps(EnablementTool.status_fields() | payload | view.to_dict())

    def _provider_block(
        self,
        # None is the session's "no provider declared" state, reported as such.
        provider: str | None,
    ) -> ProviderReadiness:
        """Return the ``provider_status`` block for the state-declared provider.

        Three cases, each a distinct :attr:`ProviderReadiness.reason` from
        the closed :data:`~punt_vox.core.types.provider.ProviderStatusReason`
        set (whose enumeration comment lists which code path produces
        each value):

        * ``unconfigured`` -- the session declares no provider (F1).
          Answered here without a daemon round-trip because the missing
          provider is a client-side fact; asking voxd would be a wasted
          call.
        * ``voxd_unavailable`` -- the ``provider_status`` op cannot be
          reached (F6).  Mirrors :meth:`MusicStateView.unavailable`: the
          client sees an ``unavailable`` block rather than an exception
          across the ``mic:status`` boundary.
        * ``ok`` / ``no_credentials`` / ``unknown_provider`` -- built by
          the daemon in :meth:`ProviderCredentials.report` and carried
          through :class:`~punt_vox.core.types.provider.ProviderStatusPayload`
          verbatim (see F2, F4).  The daemon owns the verdict; the server
          just picks out the row for the declared provider.
        """
        if provider is None:
            return ProviderReadiness(
                name="",
                ready=False,
                reason="unconfigured",
                detail=str(ProviderNotConfiguredError.for_mcp()),
            )
        try:
            payload = self._client().provider_status(provider)
        except _DAEMON_ERRORS as exc:
            return ProviderReadiness(
                name=provider,
                ready=False,
                reason="voxd_unavailable",
                detail=str(exc),
            )
        row = payload.find(provider)
        if row is None:
            # ``ProviderStatusHandler`` returns a one-row list for a
            # named request, so a missing row is a daemon-side protocol
            # bug rather than a routine outcome -- rare, but honest to
            # report rather than fabricate a verdict.
            return ProviderReadiness(
                name=provider,
                ready=False,
                reason="voxd_unavailable",
                detail=f"daemon returned no provider_status row for {provider!r}",
            )
        return row
