"""WebSocket client for voxd audio daemon.

Lightweight -- imports only stdlib + websockets.
Used by the MCP server, hook handlers, and CLI commands.
"""

from __future__ import annotations

import io
import logging
import shutil
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from types import TracebackType
    from typing import IO

    from punt_vox.core.types.voice_selection import VoiceSelection
    from punt_vox.core.voice_target import VoiceTarget

from punt_vox.client.album_export import AlbumExport, ExportManifest
from punt_vox.client.command import CommandChannel
from punt_vox.client.play_result import PlayResult
from punt_vox.client.recordings import RecordingWire
from punt_vox.client.results import (
    CacheStatus,
    RecordingSummary,
    RecordResult,
    SynthesizeResult,
)
from punt_vox.client.transport import VoxdTransport
from punt_vox.core.types.health import HealthStatus
from punt_vox.core.types.programs import JsonObject, PromptSet
from punt_vox.core.types.provider import ProviderStatusPayload
from punt_vox.core.types.synthesis import SynthesisSpec

__all__ = ["VoxClient"]

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Timeouts — values in seconds
# ---------------------------------------------------------------------------

_TIMEOUT_SYNTHESIS = 30.0
_TIMEOUT_SHORT = 5.0
# Provider operations can take 10s. Verified status may also wait for
# synthesis to release the daemon's env lock.
_TIMEOUT_PROVIDER = 30.0
# play waits for the host-side playback to FINISH (not just enqueue) so a
# failure surfaces, so its deadline must cover a full track. Bounded like the
# record cap so a wedged daemon is still detected within ten minutes.
_TIMEOUT_PLAYBACK = 600.0
# fetch reassembles the chunked stream (fetch_begin -> chunk* -> fetch_end); the
# 120s is a whole-stream deadline, not per-frame, so a large recording over the
# documented remote/SSH-tunnel path must finish within it. A cold one-shot
# retrieval affords the wait; raise it if a big transfer is abandoned mid-stream.
_TIMEOUT_FETCH = 120.0

# record synthesizes to a file that may take minutes for long text (a fresh
# 6000-char ElevenLabs synthesis was measured at ~2m). Scale the wait with the
# text length rather than a fixed cap so a legitimate long synthesis is never
# abandoned, while an absolute ceiling still detects a hung daemon within a
# bounded window regardless of input length.
_RECORD_TIMEOUT_BASE = 60.0
_RECORD_TIMEOUT_PER_CHAR = 0.05
_RECORD_TIMEOUT_MAX = 600.0

# music_new generates one ElevenLabs track (measured minutes for a fresh track);
# the daemon acks 'generating' first, but the client still bounds the wait so a
# wedged provider is detected. Generous, matching the record ceiling.
_TIMEOUT_MUSIC_NEW = 600.0


class VoxClient:
    """Asynchronous client for the voxd audio daemon.

    Speaks voxd's RPC surface over one WebSocket connection: play speech
    (:meth:`synthesize`), play a bundled chime (:meth:`chime`), synthesize
    to MP3 bytes (:meth:`record`), list voices (:meth:`voices`), read daemon
    health (:meth:`health`), and carry session-free commands
    (:attr:`commands`), which :class:`~punt_vox.client.programs.ProgramClient`
    uses for the audio *program* controls.

    Lifecycle: call :meth:`connect` once before the first request and
    :meth:`close` when finished, or use the client as an async context
    manager, which connects on entry and closes on exit::

        async with VoxClient() as vox:
            await vox.synthesize("build finished")

    A single client is meant to be reused across many calls; it re-reads the
    daemon's port and reconnects on its own if voxd restarts between
    requests. Connection and protocol validation failures raise a
    :class:`~punt_vox.VoxError`
    (:class:`~punt_vox.VoxdConnectionError` when the daemon is unreachable,
    :class:`~punt_vox.VoxdProtocolError` on an unexpected reply).

    With no *host*/*port*/*token*, the client resolves them from the
    ``VOXD_HOST``/``VOXD_PORT``/``VOXD_TOKEN`` environment variables and the
    daemon's run-directory files -- the usual local-daemon case.
    """

    __slots__ = ("_commands", "_transport")

    _transport: VoxdTransport
    _commands: CommandChannel

    def __new__(
        cls,
        host: str | None = None,
        port: int | None = None,
        token: str | None = None,
    ) -> Self:
        """Create a Vox client."""
        self = super().__new__(cls)
        self._transport = VoxdTransport(host, port, token)
        self._commands = CommandChannel(self._transport)
        return self

    @property
    def commands(self) -> CommandChannel:
        """The session-free command channel over this client's connection."""
        return self._commands

    # -- connection lifecycle ------------------------------------------------

    async def connect(self) -> None:
        """Connect to voxd WebSocket. Call once before sending messages.

        Raises:
            VoxdConnectionError: If the endpoint is unavailable, unreadable, or rejects
                the handshake.
        """
        await self._transport.connect()

    async def close(self) -> None:
        """Close the WebSocket connection."""
        await self._transport.close()

    async def __aenter__(self) -> Self:
        """Connect on entry so the client is ready to send."""
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close the connection on exit, whether or not the body raised."""
        await self.close()

    # -- public API ----------------------------------------------------------

    async def synthesize(
        self,
        text: str,
        spec: SynthesisSpec | None = None,
        *,
        once: int | None = None,
        timeout: float | None = None,
    ) -> SynthesizeResult:
        """Send synthesize request. Audio plays on server.

        *spec* bundles the voice/provider/rate parameters; *once* is the dedup
        TTL window. The daemon acknowledges only after synthesis finishes,
        so long text may need a longer deadline.

        Args:
            once: Deduplication window in seconds; None disables deduplication.
            timeout: Seconds to wait for the playing acknowledgement, including
                synthesis time. None uses the 30-second default.

        Returns:
            Request identity, cache-hit signal, and deduplication status. Playback
            may still be in progress when the call returns.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
            ValueError: If a deduplication timestamp is not numeric.
            TypeError: If a deduplication timestamp is null or cannot become seconds.
        """
        request_id = uuid.uuid4().hex[:12]
        msg: dict[str, object] = {
            "type": "synthesize",
            "id": request_id,
            "text": text,
            **(spec or SynthesisSpec()).to_client_kwargs(),
        }
        if once is not None:
            msg["once"] = once

        responses = await self._transport.send_and_drain(
            msg,
            timeout=timeout if timeout is not None else _TIMEOUT_SYNTHESIS,
            terminal_type="done",
            early_terminal="playing",
        )
        return SynthesizeResult.from_terminal(
            request_id, responses[-1] if responses else {}
        )

    async def chime(self, signal: str) -> PlayResult:
        """Play a bundled chime asset.

        Returns:
            Whether a live voice call dropped the chime.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        msg: dict[str, object] = {"type": "chime", "signal": signal}
        responses = await self._transport.send_and_drain(
            msg, timeout=_TIMEOUT_SHORT, terminal_type="done", early_terminal="playing"
        )
        return PlayResult.from_terminal(responses[-1] if responses else {})

    async def record(
        self,
        text: str,
        spec: SynthesisSpec | None = None,
        *,
        name: str | None = None,
    ) -> RecordResult:
        """Synthesize into the daemon's store; return a locator, not a path.

        No audio crosses the wire and the client names no daemon path. The
        daemon stores the MP3 under a validated bare *name* or, when that is
        None, a content-addressed name, and returns a :class:`RecordResult`
        locator (store id/name, store path, byte count). *spec* bundles the
        voice/provider/rate parameters. The response deadline scales with the
        text length (bounded) so a long synthesis is not abandoned by a
        premature timeout.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        request_id = uuid.uuid4().hex[:12]
        msg: dict[str, object] = {
            "type": "record",
            "id": request_id,
            "text": text,
            **(spec or SynthesisSpec()).to_client_kwargs(),
        }
        # Send name whenever it is not None -- including an explicit "" -- so
        # the daemon is the single authority on name validity: it rejects an
        # empty name pre-ack. Only an absent name (None) is content-addressed.
        if name is not None:
            msg["name"] = name

        scaled = _RECORD_TIMEOUT_BASE + _RECORD_TIMEOUT_PER_CHAR * len(text)
        timeout = min(scaled, _RECORD_TIMEOUT_MAX)
        responses = await self._transport.send_and_drain(
            msg, timeout=timeout, terminal_type="audio"
        )
        return RecordResult.from_audio(responses[-1] if responses else {})

    async def play(self, ref: str) -> PlayResult:
        """Play a stored recording on the daemon host by its store reference.

        *ref* is a bare store name (never a path). The daemon resolves it inside
        its recordings root, refusing any absolute or traversing reference, and
        plays it through its serialized queue -- so audio comes out on the
        machine with speakers, not on a remote client.

        Waits for the terminal ``done`` after the ``playing`` ack, i.e. for
        playback to actually finish, so a host-side failure (missing player,
        unplayable file, played-nothing) arrives as an error frame -- the daemon
        turns it into a ``VoxdProtocolError`` here -- rather than a silent
        success. This mirrors local ``vox play <file>``, which blocks until the
        player exits.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.

        Returns:
            Whether a live voice call kept the recording from playing.
        """
        msg: dict[str, object] = {
            "type": "play",
            "id": uuid.uuid4().hex[:12],
            "ref": ref,
        }
        responses = await self._transport.send_and_drain(
            msg, timeout=_TIMEOUT_PLAYBACK, terminal_type="done"
        )
        return PlayResult.from_terminal(responses[-1] if responses else {})

    async def fetch(self, ref: str) -> bytes:
        """Return a stored recording's bytes, reassembled from the chunked stream.

        *ref* is a bare store name. The daemon streams the file as
        ``fetch_begin`` -> ``chunk``* -> ``fetch_end`` in bounded per-frame memory,
        so a recording of any size retrieves in full; the transport reassembles
        the chunks in order and verifies the byte count and sha256 before
        returning. A mid-stream fault raises a :class:`~punt_vox.VoxdProtocolError`
        and the partial is discarded.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        with io.BytesIO() as sink:
            await self._transport.fetch_into(
                RecordingWire.fetch_request(ref), sink, timeout=_TIMEOUT_FETCH
            )
            return sink.getvalue()

    async def fetch_into(self, ref: str, sink: IO[bytes]) -> int:
        """Copy a stored recording to *sink* and return its verified byte count.

        Writes run on the calling event loop; supply a fast sink such as a
        buffer or a local file on a dedicated loop. The timeout covers frame
        reads, not a blocked write. The caller owns flushing and cleanup.
        """
        return await self._transport.fetch_into(
            RecordingWire.fetch_request(ref), sink, timeout=_TIMEOUT_FETCH
        )

    async def _fetch_part(self, album_id: str, part: str) -> bytes:
        """Return one album part's bytes, reassembled from the chunked stream.

        The album is addressed by its catalog id and the *part* by its bare name;
        the daemon catalog-resolves the album and validates the part inside it.
        Reassembly, ordering, and integrity checks are the recording ``fetch`` path.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        msg: dict[str, object] = {
            "type": "fetch",
            "id": uuid.uuid4().hex[:12],
            "album": album_id,
            "part": part,
        }
        with io.BytesIO() as sink:
            await self._transport.fetch_into(msg, sink, timeout=_TIMEOUT_FETCH)
            return sink.getvalue()

    # -- recordings store (rec group) ---------------------------------------

    async def rec_list(self) -> tuple[RecordingSummary, ...]:
        """Return the store's recordings (name + bytes), the ``rec list`` view.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        msg: dict[str, object] = {"type": "rec_list", "id": uuid.uuid4().hex[:12]}
        with self._commands.guard():
            async with self._transport.exchange(msg) as exchange:
                return await RecordingWire(
                    exchange, timeout=_TIMEOUT_SHORT
                ).read_listing()

    async def rec_remove(self, ref: str) -> None:
        """Delete recording *ref* from the store (a hostile/absent ref raises).

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        await self._commands.send("rec_remove", ref=ref)

    # -- cache (daemon-owned MP3 quip cache) --------------------------------

    async def cache_status(self) -> CacheStatus:
        """Return the daemon cache's entry count, size, and path.

        Routes through the daemon so the numbers describe the daemon's *own*
        cache -- the one synthesis reads and writes -- not a client-local
        directory, honoring ``VOXD_HOST``/``PORT``/``TOKEN`` like every other
        command. ``path`` is the daemon-side cache path.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        resp = await self._commands.send("cache_status")
        with self._commands.guard():
            return CacheStatus.from_wire(JsonObject.coerce(resp, "cache_status"))

    async def cache_clear(self) -> int:
        """Delete every entry in the daemon cache; return the count deleted.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        resp = await self._commands.send("cache_clear")
        with self._commands.guard():
            return JsonObject.coerce(resp, "cache_clear").require_int("cleared")

    async def set_log_level(self, level: str) -> str:
        """Set the daemon's log level; return the effective level it applied.

        The daemon clamps *level* server-side to the INFO audit floor, so a
        request for a stricter level comes back as ``info`` -- the audit trail is
        never blinded. ``info`` or ``debug`` in normal use.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        resp = await self._commands.send("set_log_level", level=level)
        with self._commands.guard():
            return JsonObject.coerce(resp, "set_log_level").require_str("level")

    # -- music catalog (music group) ----------------------------------------

    async def music_new(self, prompts: PromptSet, name: str | None = None) -> str:
        """Create one track into a fresh catalog album; return its bare album id.

        The daemon sends a ``generating`` ack before the long generation, then the
        terminal ``album`` frame; an empty/bad prompt raises. *prompts* is the
        one-track :class:`PromptSet` both surfaces build for ``music new``; its
        verbatim ``base`` rides the wire as ``base_prompt`` (the same authored-
        input key ``program_on`` uses) -- the client expands nothing.

        Raises:
            VoxdProtocolError: If the daemon does not return an album response.
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
        """
        fields: dict[str, object] = {"base_prompt": prompts.base}
        if name is not None:
            fields["name"] = name
        msg: dict[str, object] = {
            "type": "music_new",
            "id": uuid.uuid4().hex[:12],
            **fields,
        }
        responses = await self._transport.send_and_drain(
            msg, timeout=_TIMEOUT_MUSIC_NEW, terminal_type="album"
        )
        terminal = responses[-1] if responses else {}
        with self._commands.guard():
            album = JsonObject.coerce(terminal, "album")
            if (kind := album.opt_str("type")) != "album":
                reason = f"expected 'album', got {kind!r}"
                raise ValueError(reason)
            return album.require_str("album_id")

    async def music_remove(self, album_id: str) -> None:
        """Delete a catalog album by id (a playing album is refused, D-2).

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        await self._commands.send("music_remove", album=album_id)

    async def music_get(self, album_id: str, dest_dir: Path) -> AlbumExport:
        """Copy an album into *dest_dir* as ``<album-name>/`` of its parts.

        Fetches the manifest and refuses an album with no ready parts before
        touching *dest_dir* -- exporting an empty album would leave a hollow
        directory that then blocks a real export of the same album on the
        collision guard. With parts to write, it creates the album directory
        (refusing a collision, D-1), then chunk-fetches every part and writes it
        atomically. On any failure the half-written directory is removed, so a
        fault leaves nothing. Parts the daemon reports missing on disk (deleted
        out of band) are skipped and named on the returned export.

        Raises:
            ValueError: If the album has no parts to fetch.
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
            OSError: If the destination cannot be created or written.
            FileExistsError: If the destination album directory already exists.
        """
        reply = await self._commands.send("music_manifest", album=album_id)
        with self._commands.guard():
            manifest = ExportManifest.parse(reply)  # names validated pre-mkdir
        manifest.require_parts(album_id)  # fail before mkdir: CWD left untouched
        target = dest_dir / manifest.album
        target.mkdir(parents=True)  # exist_ok=False: a collision raises (D-1)
        try:
            for part in manifest.parts:
                data = await self._fetch_part(album_id, part)
                manifest.write_part(target / part, data)
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise
        return AlbumExport(target, manifest.missing)

    async def voices(self, target: VoiceTarget) -> list[str]:
        """List the target's voices, using its default model if unspecified.

        State is the sole authority on which provider voxd runs, so the
        caller names it explicitly on every roster fetch: the wire never
        omits ``provider`` and the daemon never has to guess. Defaulting
        to ``[]`` on a missing key would hide a misbehaving daemon behind
        a provider that genuinely offers no voices.

        Raises:
            VoxdProtocolError: If the response does not contain a voices list.
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
        """
        msg = target.request()
        resp = await self._transport.send_and_recv(msg, timeout=_TIMEOUT_PROVIDER)
        with self._commands.guard():
            raw = JsonObject.coerce(resp, "voices").require_list("voices")
            voices = [name for name in raw if isinstance(name, str)]
            if len(voices) != len(raw):
                reason = "voices field 'voices' must be a list of strings"
                raise ValueError(reason)
            return voices

    async def select_voice(
        self,
        *,
        provider: str | None = None,  # None: this request does not name a provider.
        model: str | None = None,  # None: this request does not name a model.
        voice: str | None = None,  # None: this request does not name a voice.
    ) -> VoiceSelection:
        """Change one of the daemon's provider, model or voice; return all three.

        At most one field is named. The daemon cascades the others (a new
        provider takes its first model and voice, a new model its first voice)
        and answers the whole triple with a result code. With no field it
        returns the choice now held, choosing a default first when nothing is
        held, so the reply is never a partial choice. A refusal
        (``noCredentials``, ``emptyRoster``, ``unknownModel``, ``unknownVoice``)
        is a reply, not an exception: the held choice is unchanged and the reply
        carries the unchanged triple and the sentence to show.

        Raises:
            ValueError: If more than one field is named.
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        named = {
            name: value
            for name, value in (
                ("provider", provider),
                ("model", model),
                ("voice", voice),
            )
            if value is not None
        }
        if len(named) > 1:
            msg = "select_voice takes at most one of provider, model and voice"
            raise ValueError(msg)
        msg_out: dict[str, object] = {
            "type": "select_voice",
            "id": uuid.uuid4().hex[:12],
            **named,
        }
        resp = await self._transport.send_and_recv(msg_out, timeout=_TIMEOUT_PROVIDER)
        return CommandChannel.read_selection(resp)

    async def health(self, *, output_dirs: bool = False) -> HealthStatus:
        """Return the daemon's health snapshot (liveness, port, version).

        Set *output_dirs* to also probe the daemon's album output directory.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        msg: dict[str, object] = {"type": "health"}
        if output_dirs:
            msg["output_dirs"] = True
        resp = await self._transport.send_and_recv(msg, timeout=_TIMEOUT_SHORT)
        return HealthStatus.from_wire(resp)

    async def provider_status(
        self, provider: str | None = None, *, verify: bool = False
    ) -> ProviderStatusPayload:
        """Return the daemon's per-provider readiness verdict and its preferred name.

        With *provider* omitted (or ``None``) the reply carries every
        registered provider's readiness plus the daemon's ``preferred``
        proposal -- the shape :mod:`punt_vox.setup.doctor` renders and
        :mod:`punt_vox.setup.enablement` consults.  With *provider* set, the
        reply carries just that one row (still a
        :class:`~punt_vox.core.types.provider.ProviderStatusPayload`, so the
        parsing path does not fork); ``preferred`` rides on both shapes
        because it is answered from the same requirement map and costs
        nothing to include.

        Never cached client-side: the readiness answer moves with the
        daemon's environment (a fresh ``AWS_PROFILE`` export, a key
        removed from ``keys.env``), so a status surface reading a
        cached value would tell the user "yes, ready" long after the
        credential vanished.  The daemon's check is cheap enough that
        one WebSocket round-trip per ``mic:status`` call is the right
        cost for a live answer.

        *verify* (``vox doctor``) asks the daemon to confirm each ready
        provider with an authenticated live call, so a present but
        rejected key reports ``check_failed`` rather than ``ready``.

        Raises:
            VoxdConnectionError: If the daemon is unreachable or the connection is lost.
            VoxdRejectionError: If the daemon rejects the request.
            VoxdProtocolError: If the reply is not a JSON object, fields fail
                validation, or the response deadline expires.
        """
        msg: dict[str, object] = {
            "type": "provider_status",
            "id": uuid.uuid4().hex[:12],
        }
        if provider is not None:
            msg["provider"] = provider
        if verify:
            msg["verify"] = True
        deadline = _TIMEOUT_PROVIDER if verify else _TIMEOUT_SHORT
        resp = await self._transport.send_and_recv(msg, timeout=deadline)
        with self._commands.guard():
            return ProviderStatusPayload.from_wire(
                JsonObject.coerce(resp, "provider_status")
            )
