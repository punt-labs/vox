"""The MCP session's in-memory settings, seeded from ``vox.md`` + ``vox.local.md``."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from punt_vox.core import dirs
from punt_vox.core.config import ConfigStore, SpeakMode
from punt_vox.core.session_spec import SessionSpec
from punt_vox.core.types.synthesis import SynthesisSpec

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.vibe import VibeChange

__all__ = ["SessionConfig"]

_VALID_NOTIFY_MODES = frozenset({"y", "n", "c"})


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

    @staticmethod
    def read_dir() -> Path:
        """Return the config dir a read from cwd uses: the repo's, else the global."""
        return dirs.resolve_config_dir()

    @staticmethod
    def write_dir() -> Path:
        """Return the per-repo config dir a setting write from cwd lands in.

        Looked up through ``dirs`` at call time, so a test that redirects
        ``punt_vox.core.dirs`` is honoured on the next call.
        """
        return dirs.writable_config_dir()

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
        config_dir = dirs.resolve_config_dir()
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
