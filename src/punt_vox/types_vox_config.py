"""A snapshot of vox config, and the reads and writes the command layer makes on it.

Defined apart from the store that reads ``vox.md`` and ``vox.local.md`` so a
command, the panel or a hook can name the snapshot and the store's interface
without importing the file layer.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, Self

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

__all__ = ["CommandStore", "VoxConfig"]


@dataclass(frozen=True, slots=True)
class VoxConfig:
    """Snapshot of all config fields from vox.md + vox.local.md."""

    notify: str  # "y" | "c" | "n"
    speak: str  # "y" | "n"
    vibe_mode: str  # "auto" | "manual" | "off"
    voice: str | None
    provider: str | None
    model: str | None
    vibe: str | None
    vibe_tags: str | None
    log_level: str = "info"  # "info" | "debug" -- the quiet default is info
    vibe_nudge_turns: int = 0
    repo_name: str | None = None

    @classmethod
    def from_fields(
        cls,
        fields: dict[str, str],
        *,
        repo_name: str | None,
        source: str,
    ) -> Self:
        """Build a config from a raw field dict, applying validation and defaults.

        *source* names the file a present-but-invalid ``vibe_mode`` came from,
        so the warning points at the offending config rather than a bare value.
        """
        # ConfigStore.read has already dropped invalid values, layer by layer.
        notify = fields.get("notify", "n")
        speak = fields.get("speak", "y")

        # Warn before defaulting because auto can enable unwanted nudges.
        vibe_mode = fields.get("vibe_mode", "auto")
        if vibe_mode not in ("auto", "manual", "off"):
            logger.warning(
                "Invalid vibe_mode %r in %s, using 'auto'", vibe_mode, source
            )
            vibe_mode = "auto"

        # An absent or unrecognised log_level is the quiet default; only "debug"
        # raises verbosity, so a garbled value never accidentally silences INFO.
        log_level = fields.get("log_level", "info").lower()
        if log_level not in ("info", "debug"):
            log_level = "info"

        return cls(
            notify=notify,
            speak=speak,
            vibe_mode=vibe_mode,
            voice=fields.get("voice"),
            provider=fields.get("provider"),
            model=fields.get("model"),
            vibe=fields.get("vibe"),
            vibe_tags=fields.get("vibe_tags"),
            log_level=log_level,
            vibe_nudge_turns=cls._parse_int(fields.get("vibe_nudge_turns")),
            repo_name=repo_name,
        )

    @staticmethod
    def _parse_int(raw: str | None) -> int:
        """Return *raw* as a non-negative int, defaulting to 0 on absence or garbage."""
        if raw is None:
            return 0
        try:
            return max(0, int(raw))
        except ValueError:
            return 0


class CommandStore(Protocol):
    """The config reads and writes the command layer makes."""

    def read(self) -> VoxConfig:
        """Return every config field."""
        ...

    def write_field(
        self,
        key: str,
        value: str,
        *,
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        """Write one field."""
        ...

    def write_fields(
        self,
        updates: dict[str, str],
        *,
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        """Write several fields in one write."""
        ...
