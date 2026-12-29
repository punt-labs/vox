"""Synchronous facade over :class:`~punt_vox.client.vox_client.VoxClient`.

``VoxClientSync`` is a thin humble object for hooks and the CLI: each method
hands the matching :class:`VoxClient` coroutine to a composed
:class:`SyncDriver`, which opens a connection, awaits the operation, and closes.
The music Program controls are not here:
:class:`~punt_vox.client.gateway.ClientProgramGateway` drives them through its
own driver.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Self

from punt_vox.client.album_export import AlbumExport
from punt_vox.client.driver import SyncDriver
from punt_vox.client.play_result import PlayResult
from punt_vox.client.results import (
    CacheStatus,
    RecordingSummary,
    RecordResult,
    SynthesizeResult,
)
from punt_vox.core.types.health import HealthStatus
from punt_vox.core.types.programs import PromptSet
from punt_vox.core.types.provider_status_view import ProviderStatusView
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_selection import VoiceSelection

if TYPE_CHECKING:
    from typing import IO

    from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest
    from punt_vox.core.types.session_view import SessionView, ViewRequest
    from punt_vox.core.types.vibe_nudge import NudgeReply, NudgeRequest
    from punt_vox.core.types.voice_request import SelectionRequest
    from punt_vox.core.voice_target import VoiceTarget

__all__ = ["VoxClientSync"]


class VoxClientSync:
    """Synchronous client for the voxd audio daemon.

    Exposes the synthesis, recording, catalog, cache and health RPCs of
    :class:`VoxClient` as plain blocking methods, for callers not running an
    event loop (hooks, CLI commands, one-off scripts).

    Lifecycle: there is nothing to open or close. Each call opens a fresh
    connection, drives it to completion, and closes it, so a caller just
    constructs the client and invokes methods::

        vox = VoxClientSync()
        vox.synthesize("build finished")

    The per-call connection is deliberate: sync callers are short-lived, so
    pooling would add complexity for no gain. Connection and protocol validation
    failures raise :class:`~punt_vox.VoxError`. With no arguments, host, port,
    and token resolve from the ``VOXD_*`` environment variables and the daemon's
    run-directory files.
    """

    __slots__ = ("_driver",)

    _driver: SyncDriver

    def __new__(
        cls,
        host: str | None = None,  # None: the VOXD_HOST environment default.
        port: int | None = None,  # None: the port the daemon published.
        token: str | None = None,  # None: the daemon's token file.
    ) -> Self:
        """Create a synchronous Vox client."""
        self = super().__new__(cls)
        self._driver = SyncDriver(host, port, token)
        return self

    def synthesize(
        self,
        text: str,
        spec: SynthesisSpec | None = None,
        *,
        once: int | None = None,
        timeout: float | None = None,
    ) -> SynthesizeResult:
        """Send synthesize request. Audio plays on server.

        *spec* bundles the voice/provider/rate parameters; *once* is the dedup
        TTL in seconds. *timeout* overrides how long to wait for voxd's 'playing'
        acknowledgement, including synthesis time; None uses 30 seconds.
        See :class:`SynthesizeResult`
        for the returned fields -- in particular the ``deduped`` flag that
        surfaces when ``once=<ttl>`` matches an identical text already
        played within the window.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
            ValueError: If a deduplication timestamp is not numeric.
            TypeError: If a deduplication timestamp is null or cannot become seconds.
        """
        return self._driver.drive(
            lambda c: c.synthesize(text, spec, once=once, timeout=timeout)
        )

    def chime(self, signal: str) -> PlayResult:
        """Play a bundled chime asset; the result says whether a call dropped it.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.chime(signal))

    def record(
        self,
        text: str,
        spec: SynthesisSpec | None = None,
        *,
        name: str | None = None,
    ) -> RecordResult:
        """Synthesize into the daemon's store; return a locator, not a path.

        Returns a :class:`RecordResult` locator (store id/name, store path,
        byte count). The daemon owns the file; no audio crosses the wire and the
        client names no daemon path.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.record(text, spec, name=name))

    def play(self, ref: str) -> PlayResult:
        """Play a stored recording on the daemon host by its store reference.

        The result says whether a live voice call kept it from playing.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.play(ref))

    def fetch(self, ref: str) -> bytes:
        """Return a stored recording's bytes by its store reference.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.fetch(ref))

    def fetch_into(self, ref: str, sink: IO[bytes]) -> int:
        """Copy a recording into a caller-owned sink and return its verified size."""
        return self._driver.drive(lambda c: c.fetch_into(ref, sink))

    def voices(self, target: VoiceTarget) -> list[str]:
        """List the target's voices, using its default model if unspecified.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.voices(target))

    def select_voice(self, request: SelectionRequest) -> VoiceSelection:
        """Change one of the daemon's provider, model or voice; return all three.

        Sync twin of :meth:`VoxClient.select_voice`.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.select_voice(request))

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        """Change a repo's notify level, speak mode or vibe; return what was written.

        Sent through the client's command channel.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.commands.settings(request))

    def session_view(self, request: ViewRequest) -> SessionView:
        """Return the notify level, speak mode and vibe in force for *request*.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.commands.view(request))

    def vibe_nudge(self, request: NudgeRequest) -> NudgeReply:
        """Count one prompt toward the vibe reminder; return where the count stands.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.commands.nudge(request))

    def health(
        self, *, timeout: float | None = None, output_dirs: bool = False
    ) -> HealthStatus:
        """Return the daemon's health snapshot (liveness, port, version).

        *timeout* bounds the whole call, connect included, in seconds; a
        bounded poll passes what is left of its wait. Absent (``None``), the
        client's own per-step timeouts apply, as for every other call.
        Set *output_dirs* to also probe the daemon's album output directory.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(
            lambda c: c.health(output_dirs=output_dirs), within_s=timeout
        )

    def provider_status(
        self, provider: str | None = None, *, verify: bool = False
    ) -> ProviderStatusView:
        """Return the daemon's provider readiness set + its preferred proposal.

        Sync twin of :meth:`VoxClient.provider_status`; the daemon
        answer is fetched fresh on every call so ``mic:status`` and
        ``vox doctor`` report the current environment rather than a
        cached snapshot.  With *provider* omitted, the reply carries
        every registered verdict; with it set, the reply carries just
        that one row.  *verify* asks for an authenticated live check
        of each ready provider.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.provider_status(provider, verify=verify))

    # -- recordings store (rec group) ---------------------------------------

    def rec_list(self) -> tuple[RecordingSummary, ...]:
        """Return the store's recordings (name + bytes).

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.rec_list())

    def rec_remove(self, ref: str) -> None:
        """Delete recording *ref* from the store.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        self._driver.drive(lambda c: c.rec_remove(ref))

    # -- cache (daemon-owned MP3 quip cache) --------------------------------

    def cache_status(self) -> CacheStatus:
        """Return the daemon cache's entry count, size, and path.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.cache_status())

    def cache_clear(self) -> int:
        """Delete every entry in the daemon cache; return the count deleted.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.cache_clear())

    def set_log_level(self, level: str) -> str:
        """Set the daemon's log level; return the effective level it applied.

        The daemon clamps *level* to the INFO audit floor, so a stricter request
        comes back as ``info`` -- the audit trail is never blinded.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.set_log_level(level))

    # -- music catalog (music group) ----------------------------------------

    def music_new(self, prompts: PromptSet, name: str | None = None) -> str:
        """Create one track into a fresh catalog album; return its bare album id.

        Both surfaces build *prompts* as ``PromptSet.single(prompt)`` and send it,
        so the daemon receives the authored-input object (its ``base`` as the wire
        ``base_prompt``), never a bare string.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        return self._driver.drive(lambda c: c.music_new(prompts, name))

    def music_get(self, album_id: str, dest_dir: Path) -> AlbumExport:
        """Copy an album into *dest_dir* as a directory of its surviving parts.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
            ValueError: If the album has no ready parts to export.
            OSError: If the destination cannot be created or written.
            FileExistsError: If the destination album directory already exists.
        """
        return self._driver.drive(lambda c: c.music_get(album_id, dest_dir))

    def music_remove(self, album_id: str) -> None:
        """Delete an album by id; if it is being made or playing, that stops first.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        self._driver.drive(lambda c: c.music_remove(album_id))
