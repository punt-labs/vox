"""Host programs that tests start, resolved to the path the machine runs.

A bare program name handed to ``subprocess`` is looked up on whatever ``PATH``
the child inherits.  ``HostTool`` looks the name up when the command starts, on
the ``PATH`` the test process has then, and hands ``subprocess`` the absolute
path.  A program the machine lacks raises ``FileNotFoundError`` naming it, the
same error ``subprocess`` raises for a missing bare name.
"""

from __future__ import annotations

import os
import shutil
from typing import Self, final

__all__ = [
    "BASH",
    "FFMPEG",
    "GIT",
    "MAKE",
    "PACTL",
    "PAREC",
    "PGREP",
    "PKILL",
    "PS",
    "SH",
    "TMUX",
    "TRUE",
    "VOXD",
    "HostTool",
]


@final
class HostTool(os.PathLike[str]):
    """One program found on ``PATH`` each time a command starts."""

    __slots__ = ("_name",)

    _name: str

    def __new__(cls, name: str) -> Self:
        """Create the tool that runs the program called *name*."""
        self = super().__new__(cls)
        self._name = name
        return self

    def found_on(self, search_path: str | None = None) -> str:
        """Return the program's absolute path on *search_path*, or raise.

        With no *search_path* the test process's ``PATH`` is searched.  Pass the
        ``PATH`` a child will run with so the program found is the one the child
        would have found.
        """
        found = shutil.which(self._name, path=search_path)
        if found is None:
            msg = f"{self._name}: not found on PATH"
            raise FileNotFoundError(msg)
        return found

    def __fspath__(self) -> str:
        """Return the absolute path of the program, or raise if there is none."""
        return self.found_on()

    def __repr__(self) -> str:
        """Return the constructor call that rebuilds this tool."""
        return f"HostTool({self._name!r})"


BASH = HostTool("bash")
FFMPEG = HostTool("ffmpeg")
GIT = HostTool("git")
MAKE = HostTool("make")
PACTL = HostTool("pactl")
PAREC = HostTool("parec")
PGREP = HostTool("pgrep")
PKILL = HostTool("pkill")
PS = HostTool("ps")
SH = HostTool("sh")
TMUX = HostTool("tmux")
TRUE = HostTool("true")
VOXD = HostTool("voxd")
