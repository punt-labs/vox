"""The daemon-wide settings ``voxd`` reads from ``settings.json``."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.paths import config_dir
from punt_vox.core.types.programs.wire import JsonObject

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["DaemonSettings"]

_PARTS_AT_ONCE: Final = range(3, 6)
"""How many parts one creation may make at once: at least 3, at most 5."""

_DEFAULT_PARTS_AT_ONCE: Final = 3


@final
class DaemonSettings:
    """The settings that are the daemon's, not any repository's.

    A program is not tied to a repository, so how hard creation drives the
    provider is a property of the daemon. A missing file or key takes the
    default; a value out of range is refused rather than clamped, so a typo
    is reported instead of silently changing the spend rate.
    """

    __slots__ = ("_parts_at_once",)
    _parts_at_once: int

    def __new__(cls, *, parts_at_once: int = _DEFAULT_PARTS_AT_ONCE) -> Self:
        """Create settings, refusing a parts-at-once value outside 3 to 5.

        Raises:
            ValueError: If ``parts_at_once`` is outside 3 to 5.
        """
        if parts_at_once not in _PARTS_AT_ONCE:
            msg = f"parts_at_once must be 3 to 5, got {parts_at_once}"
            raise ValueError(msg)
        self = super().__new__(cls)
        self._parts_at_once = parts_at_once
        return self

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read the settings at ``path``; an absent file gives the defaults.

        A path that exists but cannot be read -- a directory, a file without
        permission -- is refused, not read as the defaults.

        Raises:
            ValueError: If the file is not a JSON object or a value is invalid.
            OSError: If the path exists but cannot be read.
        """
        if not path.exists():
            return cls()
        try:
            record = JsonObject.parse(path.read_text(encoding="utf-8"), "settings")
        except json.JSONDecodeError as exc:
            msg = f"settings file {path.name} is not valid JSON: {exc}"
            raise ValueError(msg) from exc
        parts = record.opt_int("parts_at_once")
        return cls() if parts is None else cls(parts_at_once=parts)

    @classmethod
    def installed(cls) -> Self:
        """Read the daemon's own ``settings.json`` in the vox config directory.

        Raises:
            ValueError: If the file is not a JSON object or a value is invalid.
        """
        return cls.load(config_dir() / "settings.json")

    @property
    def parts_at_once(self) -> int:
        """Return how many parts one creation makes at a time."""
        return self._parts_at_once

    def __repr__(self) -> str:
        return f"DaemonSettings(parts_at_once={self._parts_at_once})"
