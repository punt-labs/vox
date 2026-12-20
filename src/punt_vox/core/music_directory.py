"""The user's platform-standard music directory."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Final, final

_XDG_MUSIC_SETTING: Final = re.compile(r'^XDG_MUSIC_DIR="([^"]*)"', re.MULTILINE)

__all__ = ["MusicDirectory"]


@final
class MusicDirectory:
    """Resolve where this user keeps music: saved audio defaults to a folder in it."""

    __slots__ = ()

    @classmethod
    def resolve(cls) -> Path:
        r"""Return the platform-standard music directory.

        Linux:   $XDG_MUSIC_DIR from ~/.config/user-dirs.dirs,
                 fallback ~/Music
        macOS:   ~/Music
        Windows: %USERPROFILE%\Music
        """
        xdg = cls.xdg_setting() if sys.platform == "linux" else None
        # Cross-platform fallback: ~/Music exists on macOS by default,
        # is the conventional location on Linux, and is the standard
        # media library on Windows.
        return xdg or Path.home() / "Music"

    @staticmethod
    def xdg_setting() -> Path | None:  # None: no readable setting names one.
        """Read XDG_MUSIC_DIR from the current user's XDG file.

        Return None if the file is missing, unreadable, or not UTF-8, or if the
        key isn't found.
        """
        home = Path.home()
        try:
            text = (home / ".config" / "user-dirs.dirs").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        match = _XDG_MUSIC_SETTING.search(text)
        # Expand $HOME -- the only variable XDG user-dirs.dirs uses
        return Path(match.group(1).replace("$HOME", str(home))) if match else None
