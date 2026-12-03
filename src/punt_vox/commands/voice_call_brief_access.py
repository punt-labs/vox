"""Check that a brief file is not readable by other users before it is sent."""

from __future__ import annotations

import stat
from typing import TYPE_CHECKING, Final, Self, final

import typer

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["BriefAccess"]

_OTHERS: Final = stat.S_IRWXG | stat.S_IRWXO


@final
class BriefAccess:
    """A brief holds the session's notes, so only its owner may read the file.

    The file is private when its own mode shuts out group and others, or when
    the directory around it does: a ``0700`` directory keeps them out whatever
    mode the file tool gave the file.
    """

    __slots__ = ("_path",)
    _path: Path

    def __new__(cls, path: Path) -> Self:
        """Check the brief file at *path*."""
        self = super().__new__(cls)
        self._path = path
        return self

    def require_private(self) -> None:
        """Refuse a brief that other users can read.

        Raises:
            typer.BadParameter: Naming the fix, when the file and its directory
                are both open to group or others.
        """
        try:
            file_open = self._path.stat().st_mode & _OTHERS
            dir_open = self._path.resolve().parent.stat().st_mode & _OTHERS
        except OSError:
            return  # The read that follows reports an unreadable file.
        if file_open and dir_open:
            directory = self._path.resolve().parent
            raise typer.BadParameter(
                f"the brief file can be read by other users; run "
                f"`chmod 700 {directory}` (or `chmod 600 {self._path}`) and try again",
                param_hint="--brief",
            )
