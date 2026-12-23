"""The MCP session's in-memory settings, seeded from ``vox.md`` + ``vox.local.md``."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from punt_vox.core.config import ConfigStore, SpeakMode
from punt_vox.core.session_spec import SessionSpec
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.mcp.config_dir import ConfigDir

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

    def set_speak(self, mode: str) -> None:
        """Set speak mode with validation, as the user's own choice.

        The choice is marked user-initiated so future notify-enable calls
        preserve it.

        Raises:
            ValueError: If mode is not y or n.
        """
        if not SpeakMode.accepts(mode):
            msg = f"invalid speak mode: {mode!r}"
            raise ValueError(msg)
        self._speak = mode
        self._speak_explicit = True

    def start_speaking(self) -> None:
        """Turn speech on as a default, leaving the choice unmarked."""
        self._speak = "y"

    def set_vibe(self, mood: str | None = None, tags: str | None = None) -> None:
        """Set vibe mood and/or tags together."""
        if mood is not None:
            self._vibe = mood
        if tags is not None:
            self._vibe_tags = tags

    def summary_sentence(self) -> str:
        """Return the startup state as a plain sentence, not a developer dump.

        Translates the internal ``notify``/``speak`` codes into words -- e.g.
        ``ready -- chimes only, auto vibe`` -- so the one startup
        INFO reads like intent rather than ``notify=c speak=n voice=roger ...``.
        """
        if self._notify == "n":
            delivery = "notifications off"
        else:
            delivery = "chimes only" if self._speak == "n" else "spoken"
        return f"ready -- {delivery}, {self._vibe_mode} vibe"

    def stamped(self, spec: SynthesisSpec) -> SynthesisSpec:
        """Return *spec* with this session's repo and unset vibe tags.

        Provider, model and voice are not the session's to give: voxd holds that
        choice and fills what a request leaves unset.
        """
        return SessionSpec.for_cwd(self._vibe_tags).fill(spec)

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

        Every field (notify, speak, vibe_mode, vibe, vibe_tags) takes the config
        value -- the config file is the source of truth since CLI and hooks write
        there directly.

        Returns the file and cause of a settings file a lenient refresh read as
        empty, from the same read the values came from; ``None`` when every file
        read (a strict refresh raises instead).
        """
        # Resolve once: the value and its explicitness must come from one dir.
        config_dir = ConfigDir.resolve()
        store = ConfigStore(config_dir)
        cfg, unreadable = ConfigStore.read_reporting(config_dir, strict=strict)

        self._vibe = cfg.vibe
        self._vibe_tags = cfg.vibe_tags
        self._vibe_mode = cfg.vibe_mode
        self._notify = cfg.notify
        self._speak = cfg.speak

        self._speak_explicit |= store.read_field("speak") is not None

        return unreadable
