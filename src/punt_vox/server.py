"""FastMCP server for punt-vox -- mic API.

Thin client of the voxd audio daemon. Session state lives in an
in-memory dataclass; audio requests go to voxd over WebSocket
via VoxClient.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from fastmcp import FastMCP

from punt_vox import __version__
from punt_vox.client.catalog_gateway import ClientCatalogGateway
from punt_vox.client.gateway import ClientProgramGateway
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.config import ConfigStore, SpeakMode
from punt_vox.core.logging_config import configure_client_logging
from punt_vox.core.session_spec import SessionSpec
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.synthesis_errors import (
    ModelNotAvailableError,
    ProviderNotConfiguredError,
)
from punt_vox.core.usage import McpTool
from punt_vox.server_audio_tools import RecTool
from punt_vox.server_call_gate import MicCallGate
from punt_vox.server_enablement import EnablementTool
from punt_vox.server_input_error import CallerInputError
from punt_vox.server_modes import ModeTools
from punt_vox.server_music_tool import MusicTool
from punt_vox.server_status import StatusTool
from punt_vox.server_switches import ModelTool, ProviderTool, VoiceTool
from punt_vox.server_vibe import VibeTool
from punt_vox.setup.installer_registry import InstallerRegistry
from punt_vox.synthesis_batch import SegmentBatch

if TYPE_CHECKING:  # annotation-only -- kept off the runtime import graph (PY-TS-7)
    from collections.abc import Callable

    from punt_vox.core.catalog_gateway import CatalogGateway
    from punt_vox.core.program_gateway import ProgramGateway
    from punt_vox.core.vibe import VibeChange

logger = logging.getLogger(__name__)


mcp = FastMCP(
    "mic",
    instructions=(
        "Vox is a text-to-speech engine. Use these tools to speak text aloud "
        "and generate audio files.\n\n"
        "When a stop hook blocks with a \u266a phrase, write 1-2 sentences "
        "summarizing what you completed and call the unmute tool with "
        "ephemeral=true. Mood tags are pre-resolved in config \u2014 do not "
        "pass vibe_tags. No other output.\n\n"
        "Do NOT read or edit the content of .punt-labs/vox/vox.md or "
        "vox.local.md with Read, Write, Edit, or shell commands; use MCP tools "
        "or hook context. Read-only git (status, diff) is fine. The one "
        "sanctioned rewrite: when punt release run preflight reports vox.md dirty, "
        "run git stash push -- .punt-labs/vox/vox.md, release, then git stash "
        "pop --index, with vox sessions stopped first."
    ),
    version=__version__,
    middleware=[MicCallGate()],
)

_VALID_NOTIFY_MODES = frozenset({"y", "n", "c"})


# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------


@dataclass
class SessionConfig:
    """In-memory session config. Seeded from vox.md + vox.local.md."""

    _session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    _notify: str = "n"
    _speak: str = "n"
    _voice: str | None = None
    _provider: str | None = None
    _model: str | None = None
    _vibe_mode: str = "off"
    _vibe: str | None = None
    _vibe_tags: str | None = None
    _speak_explicit: bool = False

    # -- Properties (read access) ------------------------------------------

    @property
    def session_id(self) -> str:
        """Return the unique session identifier."""
        return self._session_id

    @property
    def notify(self) -> str:
        """Return the notification mode ('y', 'n', or 'c')."""
        return self._notify

    @property
    def speak(self) -> str:
        """Return the speak mode ('y' or 'n')."""
        return self._speak

    @property
    def voice(self) -> str | None:
        """Return the current voice name, or None for provider default."""
        return self._voice

    @voice.setter
    def voice(self, value: str | None) -> None:
        """Set the session's voice override."""
        self._voice = value

    @property
    def provider(self) -> str | None:
        """Return the current TTS provider name."""
        return self._provider

    @provider.setter
    def provider(self, value: str | None) -> None:
        """Set the session's provider override."""
        self._provider = value

    @property
    def model(self) -> str | None:
        """Return the current TTS model name."""
        return self._model

    @model.setter
    def model(self, value: str | None) -> None:
        """Set the session's model override."""
        self._model = value

    @property
    def vibe_mode(self) -> str:
        """Return the vibe detection mode ('auto', 'manual', or 'off')."""
        return self._vibe_mode

    @property
    def vibe(self) -> str | None:
        """Return the current vibe/mood description."""
        return self._vibe

    @property
    def vibe_tags(self) -> str | None:
        """Return the current ElevenLabs expressive tags."""
        return self._vibe_tags

    @property
    def speak_explicit(self) -> bool:
        """Return whether the user has explicitly set speak mode."""
        return self._speak_explicit

    # -- Validated setters -------------------------------------------------

    def set_notify(self, mode: str) -> None:
        """Set notification mode with validation.

        Raises:
            ValueError: If mode is not y, n, or c.
        """
        if mode not in _VALID_NOTIFY_MODES:
            msg = f"invalid notify mode: {mode!r}"
            raise ValueError(msg)
        self._notify = mode

    def set_speak(self, mode: str, *, explicit: bool = True) -> None:
        """Set speak mode with validation.

        When *explicit* is True (the default), marks the choice as
        user-initiated so future notify-enable calls preserve it.

        Raises:
            ValueError: If mode is not y or n.
        """
        if not SpeakMode.accepts(mode):
            msg = f"invalid speak mode: {mode!r}"
            raise ValueError(msg)
        self._speak = mode
        if explicit:
            self._speak_explicit = True

    def set_vibe(self, mood: str | None = None, tags: str | None = None) -> None:
        """Set vibe mood and/or tags together."""
        if mood is not None:
            self._vibe = mood
        if tags is not None:
            self._vibe_tags = tags

    def set_voice(self, voice: str | None) -> str | None:
        """Set the session voice, stripping a stray leading '@' sigil.

        Returns the normalized name that was stored, or ``None`` when *voice*
        carries no usable name (blank or a lone '@') -- the session voice is
        left unchanged in that case. Shares one normalization rule with the
        synthesis path via ``SynthesisSpec.normalize_voice``.
        """
        normalized = SynthesisSpec.normalize_voice(voice)
        if normalized is not None:
            self._voice = normalized
        return normalized

    def summary_sentence(self) -> str:
        """Return the startup state as a plain sentence, not a developer dump.

        Translates the internal ``notify``/``speak`` codes into words -- e.g.
        ``ready -- voice roger, chimes only, auto vibe`` -- so the one startup
        INFO reads like intent rather than ``notify=c speak=n voice=roger ...``.
        """
        voice = f"voice {self._voice}" if self._voice else "default voice"
        if self._notify == "n":
            delivery = "notifications off"
        else:
            delivery = "chimes only" if self._speak == "n" else "spoken"
        return f"ready -- {voice}, {delivery}, {self._vibe_mode} vibe"

    def fill_defaults(self, spec: SynthesisSpec) -> SynthesisSpec:
        """Return *spec* with unset voice/provider/model/vibe_tags from session.

        Delegates to :class:`SessionSpec` so every synthesis surface builds
        its spec through one authority: an unconfigured provider is a typed
        refusal (:class:`ProviderNotConfiguredError`) rather than a silent daemon
        guess, and a provider-alien model is rejected
        (:class:`ModelNotAvailableError`) rather than dropped.
        """
        return SessionSpec(self).fill(spec)

    def change_vibe(self, change: VibeChange) -> dict[str, str]:
        """Apply an authoritative vibe change; return the fields to persist.

        The transition rules live on ``VibeChange``; this method mirrors the
        resolved updates into the in-memory session (an empty string clears
        the field back to ``None``).  Raises ``ValueError`` for a bad mode.
        """
        updates = change.resolve()
        cleared = {field: value or None for field, value in updates.items()}
        self._vibe = cleared.get("vibe", self._vibe)
        self._vibe_tags = cleared.get("vibe_tags", self._vibe_tags)
        self._vibe_mode = updates.get("vibe_mode", self._vibe_mode)
        return updates

    @classmethod
    def from_config(cls, config_dir: Path) -> SessionConfig:
        """Read per-repo config once and return a SessionConfig."""
        store = ConfigStore(config_dir)
        cfg = store.read()
        return cls(
            _notify=cfg.notify,
            _speak=cfg.speak,
            _voice=cfg.voice,
            _provider=cfg.provider,
            _model=cfg.model,
            _vibe_mode=cfg.vibe_mode,
            _vibe=cfg.vibe,
            _vibe_tags=cfg.vibe_tags,
            _speak_explicit=store.read_field("speak") is not None,
        )

    def refresh_from_config(self, *, strict: bool = False) -> str | None:
        """Re-read config files and update self with current values.

        A settings file that exists but cannot be read counts as empty, so a
        hook-driven refresh never dies on it.  With *strict* a ``vox.md`` or
        this tree's ``vox.local.md`` that cannot be read raises instead
        (``ConfigUnreadableError``, or ``ConfigEncodingError`` for a file that
        is not UTF-8), so a tool never acts on defaults it mistook for
        settings.  The main checkout's ``vox.local.md`` stays lenient.

        Config-sourced fields (notify, speak, vibe_mode, vibe, vibe_tags)
        always take the config value -- the config file is the source of
        truth since CLI and hooks write there directly.

        A configured provider owns its model, including an unset model; a changed
        provider owns its voice the same way.
        With no configured provider, preserve in-tool overrides unless
        config supplies a value.

        Returns the file and cause of a settings file a lenient refresh read as
        empty, from the same read the values came from; ``None`` when every file
        read (a strict refresh raises instead).
        """
        # Resolve once: the value and its explicitness must come from one dir.
        config_dir = _find_config_dir()
        store = ConfigStore(config_dir)
        cfg, unreadable = ConfigStore.read_reporting(config_dir, strict=strict)

        self._vibe = cfg.vibe
        self._vibe_tags = cfg.vibe_tags
        self._vibe_mode = cfg.vibe_mode
        self._notify = cfg.notify
        self._speak = cfg.speak

        self._speak_explicit |= store.read_field("speak") is not None

        # The voice is decided against the provider being replaced, so first.
        self._voice = SessionConfig._next_voice(
            cfg.provider, cfg.voice, current=(self._provider, self._voice)
        )
        self._provider, self._model = SessionConfig._next_provider(
            cfg.provider, cfg.model, current=(self._provider, self._model)
        )
        return unreadable

    @staticmethod
    def _next_voice(
        provider: str | None,  # unset when config names no provider
        voice: str | None,  # unset when config names no voice
        *,
        current: tuple[str | None, str | None],  # session provider and voice
    ) -> str | None:  # an unset voice is a valid session state
        """Return the session voice after a refresh read *provider* and *voice*.

        A changed provider owns the voice too, even an unset one: the cached
        voice belonged to the provider that was replaced.
        """
        old_provider, old_voice = current
        if provider not in (None, old_provider) or voice is not None:
            return voice
        return old_voice

    @staticmethod
    def _next_provider(
        provider: str | None,  # unset when config names no provider
        model: str | None,  # unset when config names no model
        *,
        current: tuple[str | None, str | None],  # session provider and model
    ) -> tuple[str | None, str | None]:  # either may be unset in the session
        """Return the session provider and model after a refresh.

        A configured provider owns its model, including an unset one; with no
        configured provider an in-tool model survives unless config has one.
        """
        if provider is not None:
            return provider, model
        old_provider, old_model = current
        return old_provider, model if model is not None else old_model


# Module-level singleton; initialized in run_server().
_session: SessionConfig = SessionConfig()

# The genre playing now. The music tools keep it current on every playback
# change (play, stop) so the vibe hint never names a stale style (the daemon
# status deliberately omits subject data). Session-scoped, held apart from the
# vibe cluster so SessionConfig stays cohesive.
_music_pref = VibeTool.preference()


# ---------------------------------------------------------------------------
# Config discovery and seeding
# ---------------------------------------------------------------------------


def _find_config_dir() -> Path:
    """Return the config dir a read from cwd uses: the repo's, else the global."""
    from punt_vox.core.dirs import resolve_config_dir

    return resolve_config_dir()


def _writable_config_dir() -> Path:
    """Return the per-repo config dir a setting write from cwd lands in."""
    from punt_vox.core.dirs import writable_config_dir

    return writable_config_dir()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


# The daemon client factory; tests replace it with one returning a mock.
_voxd_client: Callable[[], VoxClientSync] = VoxClientSync


# The daemon-facing seam the music/status tools drive. A module-level value (not
# a factory) so it adds no procedural surface; tests replace it with an in-memory
# FakeProgramGateway. Its driver opens a fresh connection per call, so no session
# or owner travels with a command.
_program_tools: ProgramGateway = ClientProgramGateway.to_daemon()


def _error(message: str) -> str:
    """Return a JSON error string."""
    return json.dumps({"error": message})


# ---------------------------------------------------------------------------
# MCP tools
# ---------------------------------------------------------------------------


def unmute(
    text: str | None = None,
    voice: str | None = None,
    language: str | None = None,
    segments: list[dict[str, str]] | None = None,
    rate: int = 90,
    pause_ms: int = 500,  # noqa: ARG001 -- reserved for future multi-segment pause
    ephemeral: bool = True,  # noqa: FBT001, FBT002 -- MCP tool schema requires bool param
    stability: float | None = None,
    similarity: float | None = None,
    style: float | None = None,
    speaker_boost: bool | None = None,  # noqa: FBT001 -- MCP tool schema requires bool param
    vibe_tags: str | None = None,
) -> str:
    """Synthesize and play audio sequentially.

    Pass either a simple ``text`` string or a ``segments`` list for
    multi-voice sequential playback. Top-level ``voice`` is the default
    for this call; per-segment ``voice`` overrides it. Session-wide
    switches live on their own tools: change the TTS model with
    ``mic:model``, the provider with ``mic:provider``, and the session
    voice with ``mic:voice`` -- ``unmute``'s ``voice`` argument is a
    per-call override on this synthesis, not a session-voice write.

    Args:
        text: Simple text to speak. Ignored when segments is provided.
        voice: Per-call voice for this synthesis. If omitted, uses the
            session voice (set via ``mic:voice``) or provider default.
        language: Default ISO 639-1 language code (e.g. 'de', 'ko').
            Per-segment "language" overrides this.
        segments: List of segment objects, each with "text" (required)
            and optional "voice", "language", and "vibe_tags".
            Per-segment "vibe_tags" override the top-level default.

    Example:
            [{"voice": "roger", "text": "Hello.", "vibe_tags": "[excited]"},
             {"text": "Hi."}]
        rate: Speech rate as percentage. Defaults to 90.
        pause_ms: Pause between segments in milliseconds. Defaults to 500.
        ephemeral: Accepted and ignored; voxd manages its own playback files.
        stability: ElevenLabs voice stability (0.0-1.0).
        similarity: ElevenLabs voice similarity boost (0.0-1.0).
        style: ElevenLabs voice style/expressiveness (0.0-1.0).
        speaker_boost: ElevenLabs speaker boost toggle.
        vibe_tags: ElevenLabs expressive tags (e.g. "[warm] [satisfied]").
            When provided, writes tags to config.

    Returns:
        JSON string with synthesis results.

    Raises:
        CallerInputError: The synthesis settings or segment batch are malformed.
    """
    _session.refresh_from_config()

    # One per-call spec: validated before any side effect, filled from state below.
    spec = SynthesisSpec(
        voice=voice,
        language=language,
        rate=rate,
        stability=stability,
        similarity=similarity,
        style=style,
        speaker_boost=speaker_boost,
        vibe_tags=vibe_tags,
    )
    # ephemeral is accepted for callers but voxd cleans up internally today.
    _ = ephemeral

    # Normalize input: text -> single segment. Validate BEFORE the vibe write
    # so an error path (missing text/segments) does not leave the session
    # holding new vibe tags the caller never got to synthesize under.
    with CallerInputError.raised_for(McpTool.unmute.value):
        spec.validate()
        if segments is None:
            if text is None:
                return _error("Provide text or segments.")
            segments = [SegmentBatch.text_segment(text)]
        batch = SegmentBatch(segments)

    # Fill defaults BEFORE mutating session vibe: an F1 refusal
    # (no provider) or F7 refusal (provider-alien model) must leave the
    # session untouched, otherwise a refused call still leaks its vibe
    # tags into the next successful synthesis. The sibling verb
    # ``server_audio_tools.RecTool._new`` wraps the same SessionSpec call
    # in the same envelope; without this guard ``mic:unmute`` crashed with
    # a bare ProviderNotConfiguredError that FastMCP re-raised as a
    # protocol-level ToolError instead of the ``{"error": ...}`` shape
    # every sibling surface returns.
    try:
        defaults = _session.fill_defaults(spec)
    except (ProviderNotConfiguredError, ModelNotAvailableError) as exc:
        return _error(str(exc))

    _session.set_vibe(tags=vibe_tags)

    client = _voxd_client()

    def _synth_handler(seg_text: str, seg_spec: SynthesisSpec) -> dict[str, object]:
        result = client.synthesize(seg_text, seg_spec)
        entry: dict[str, object] = {
            "id": result.request_id,
            "text": seg_text,
            "voice": seg_spec.voice,
            "provider": seg_spec.provider,
            "cached": result.cached,
            **result.outcome_fields(),
        }
        if result.warning is not None:
            entry["warning"] = result.warning
        return entry

    return batch.render(defaults, handler=_synth_handler, error_label="Synthesis")


# The single `rec` tool: one subcommand-dispatched verb (new/list/play/get/
# remove). FastMCP builds the schema from
# the `dispatch` signature (minus self) and the daemon still owns containment and
# audit -- the tool is a thin caller. rec new fills its synthesis defaults from a
# closure yielding the live session, refreshed on each call; the classes live in
# server_audio_tools. The bare registration adds no module-level public name; the
# `MicCallGate` middleware names each call. The music catalog verbs are
# folded into the single `music` tool below (server_music_tool).
_rec_tool = RecTool(_voxd_client, lambda: _session)


def vibe(
    mood: str | None = None,
    tags: str | None = None,
    mode: str | None = None,
) -> str:
    """Set session mood and expressive tags.

    Controls how TTS voices sound during the session. Mood is a
    human-readable description; tags are ElevenLabs performance cues.

    Args:
        mood: Human-readable mood (e.g. "3am debugging", "excited").
            Stored as the ``vibe`` config field.
        tags: ElevenLabs expressive tags (e.g. "[tired] [slow]").
            Stored as ``vibe_tags``.
        mode: Vibe detection mode: "auto", "manual", or "off".
            In auto mode a prompt-time reminder nudges you to set the
            vibe from the conversation; manual uses the mood/tags you
            set here.

    Returns:
        JSON string with the updated vibe state. When music is playing, the
        reply also carries the music state and a ``music_hint`` directive telling
        you to make an album in the new mood and play it once a track is
        finished (see the ``/vibe`` skill).
    """
    tool = VibeTool(_session, _program_tools, _writable_config_dir, _music_pref)
    return tool.apply(mood, tags, mode)


# The single `music` tool: one subcommand-dispatched verb (on/off/play/next/
# list/new/get/remove). It reads the
# module globals through call-time closures so a test patching `_program_tools`
# or `_music_pref` is honoured on the next call; the classes live in
# server_music_tool. The bare registration adds no module-level public name; the
# `MicCallGate` middleware names each call.
def _catalog_gateway() -> CatalogGateway:
    """Build the production catalog gateway -- a fresh WebSocket client per call."""
    return ClientCatalogGateway(VoxClientSync())


_music_tool = MusicTool(
    lambda: _program_tools,
    _catalog_gateway,
    lambda: _music_pref,
)

# The repo enable/disable tool: one action-dispatched verb writing the same
# `.punt-labs/vox/enabled` marker `vox enable` writes, so both surfaces agree
# (tool-enable-disable.md 2.14). Repo file operations, not daemon-owned state.
# The installers arrive from `vox mcp` in run_server(); until then the registry
# is empty, so a call made before start-up answers an error naming the missing
# installer and writes nothing -- it never enables half of vox.
_installers = InstallerRegistry()
_enablement_tool = EnablementTool.in_cwd(lambda: _installers)


# The three switch tools -- one MCP tool per engine capability (§4a). Each
# holds call-time providers so a test patching the server's module globals is
# honoured on the next call, and each writes through the same
# ``ConfigStore.write_field`` choke-point the CLI uses. ``mic:voice`` lists voices
# when called without an argument.
_model_tool = ModelTool(lambda: _session, _writable_config_dir, _voxd_client)
_provider_tool = ProviderTool(lambda: _session, _writable_config_dir, _voxd_client)
_voice_tool = VoiceTool(lambda: _session, _writable_config_dir, _voxd_client)


# The two mode tools. Like the switch tools they hold call-time providers and
# write through ``ConfigWriter``, so a fault is an error envelope and a notice
# the write raised rides the reply; the class lives in server_modes.
_mode_tools = ModeTools(lambda: _session, lambda: _writable_config_dir())
notify = _mode_tools.notify
speak = _mode_tools.speak


# The status tool reads the session, the program gateway and the daemon client
# through call-time providers, so a replaced module value is honoured on the next
# call; the class lives in server_status.
_status_tool = StatusTool(
    lambda: _session,
    lambda: _program_tools,
    lambda: _voxd_client(),
    lambda: _music_pref,
)
status = _status_tool.status


# ---------------------------------------------------------------------------
# Tool registration
# ---------------------------------------------------------------------------

# Each tool's whole docstring is its description. Left to choose, FastMCP keeps
# only the text before the Args section; the Returns, Raises and Example sections
# tell the calling agent what a reply carries and how to shape a segment list, so
# the docstring is passed whole. FastMCP still parses the Args section, so each
# parameter's entry there also becomes its description in the input schema.
_TOOLS: tuple[tuple[McpTool, Callable[..., str]], ...] = (
    (McpTool.unmute, unmute),
    (McpTool.rec, _rec_tool.dispatch),
    (McpTool.vibe, vibe),
    (McpTool.music, _music_tool.dispatch),
    (McpTool.enablement, _enablement_tool.dispatch),
    (McpTool.model, _model_tool.dispatch),
    (McpTool.provider, _provider_tool.dispatch),
    (McpTool.voice, _voice_tool.dispatch),
    (McpTool.notify, notify),
    (McpTool.speak, speak),
    (McpTool.status, status),
)
for _tool, _fn in _TOOLS:
    mcp.tool(_fn, name=_tool.value, description=_fn.__doc__)


# ---------------------------------------------------------------------------
# Server lifecycle
# ---------------------------------------------------------------------------


def run_server(installers: InstallerRegistry) -> None:
    """Run the MCP server with stdio transport.

    *installers* is the registry ``vox`` filled; ``mic:enablement`` looks the
    AI tool's installer up in it.
    """
    global _session, _installers

    _installers = installers
    configure_client_logging(role="mcp")
    logger.info("Starting vox MCP server (mic)")

    # Seed session config from per-repo config if it exists.
    _session = SessionConfig.from_config(_find_config_dir())

    logger.info("%s", _session.summary_sentence())

    mcp.run(transport="stdio")
