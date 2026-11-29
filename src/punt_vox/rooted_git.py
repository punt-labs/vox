"""Run git against one repository root, never a repository around it."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Self, final

__all__ = ["RootedGit"]


@final
class RootedGit:
    """Git, confined to the repository rooted at one directory.

    When git does not accept a directory as a repository it walks upward and
    answers for whichever checkout encloses it.  That checkout's ignore rules
    and index say nothing about the directory asked about, and its files are
    not the caller's to edit, so the walk is stopped at the root: git fails
    there instead of answering for someone else.
    """

    __slots__ = ("_root",)
    _root: Path

    def __new__(cls, root: Path) -> Self:
        """Bind the symlink-resolved *root*; git compares ceilings textually."""
        self = super().__new__(cls)
        self._root = root.resolve()
        return self

    @property
    def root(self) -> Path:
        """The resolved directory every command runs in."""
        return self._root

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run ``git *args`` in the root and return the finished process.

        A non-zero exit is the caller's to interpret: ``check-ignore`` and
        ``ls-files --error-unmatch`` report "no" that way.

        Raises:
            ValueError: If there is no ``git`` executable on ``PATH``.
        """
        git = shutil.which("git")
        if git is None:
            msg = "git executable not found on PATH"
            raise ValueError(msg)
        ceilings = (
            str(self._root.parent),
            os.environ.get("GIT_CEILING_DIRECTORIES", ""),
        )
        return subprocess.run(
            [git, "-C", str(self._root), *args],
            capture_output=True,
            text=True,
            check=False,
            env={
                **os.environ,
                "GIT_CEILING_DIRECTORIES": os.pathsep.join(filter(None, ceilings)),
            },
        )
