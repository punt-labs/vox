"""What a lenient settings read found it could not read."""

from __future__ import annotations

import errno
from typing import TYPE_CHECKING, Self, final

from punt_vox.config_text import ConfigEncodingError
from punt_vox.config_unreadable_error import ConfigUnreadableError

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.frontmatter_block import FrontmatterBlock

__all__ = ["SettingsProblems"]


@final
class SettingsProblems:
    """Collects the first unreadable settings file a lenient read passed over.

    A lenient read treats such a file as empty so a hook never dies on it; the
    reader that wants to say so (status) hands one of these to the same read,
    so the report describes the very snapshot the values came from.
    """

    __slots__ = ("_first",)

    _first: str | None

    def __new__(cls) -> Self:
        """Start with nothing found."""
        self = super().__new__(cls)
        self._first = None
        return self

    @property
    def reason(self) -> str | None:
        """Return the file and cause of the first problem, or None when none."""
        return self._first

    def note(self, exc: OSError | UnicodeDecodeError) -> None:
        """Record *exc*, keeping the first problem found."""
        if self._first is None:
            self._first = (
                exc.summary
                if isinstance(exc, ConfigEncodingError | ConfigUnreadableError)
                else str(exc)
            )

    def note_unfenced(self, block: FrontmatterBlock | None, path: Path) -> None:
        """Record *path* when *block* opens a frontmatter fence and never closes it."""
        if block is not None and block.unclosed:
            self.note(ConfigUnreadableError(errno.EBADMSG, "no closing ---", str(path)))
