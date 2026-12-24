"""The MCP session's in-memory settings, seeded from ``vox.md`` + ``vox.local.md``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from punt_vox.core.config import ConfigStore
from punt_vox.core.session_spec import SessionSpec
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.mcp.config_dir import ConfigDir

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["SessionConfig"]


@dataclass
class SessionConfig:
    """In-memory session config. Seeded from vox.md + vox.local.md."""

    _notify: str = "n"
    _speak: str = "n"
    _vibe_mode: str = "off"
    _vibe: str | None = None
    _vibe_tags: str | None = None

    # -- Properties (read access) ------------------------------------------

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

    @classmethod
    def from_config(cls, config_dir: Path) -> SessionConfig:
        """Read per-repo config once and return a SessionConfig."""
        cfg = ConfigStore(config_dir).read()
        return cls(
            _notify=cfg.notify,
            _speak=cfg.speak,
            _vibe_mode=cfg.vibe_mode,
            _vibe=cfg.vibe,
            _vibe_tags=cfg.vibe_tags,
        )

    def refresh_from_config(self) -> str | None:  # None: every file read.
        """Re-read config files and update self with current values.

        A settings file that exists but cannot be read counts as empty, so a
        refresh never dies on it.

        Every field (notify, speak, vibe_mode, vibe, vibe_tags) takes the config
        value: the files hold what the daemon wrote for every client.

        Returns the file and cause of a settings file read as empty, from the
        same read the values came from; ``None`` when every file read.
        """
        cfg, unreadable = ConfigStore.read_reporting(ConfigDir.resolve())

        self._vibe = cfg.vibe
        self._vibe_tags = cfg.vibe_tags
        self._vibe_mode = cfg.vibe_mode
        self._notify = cfg.notify
        self._speak = cfg.speak

        return unreadable
