"""Run git against one repository root, never a repository around it."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Self, final

__all__ = ["RootedGit"]

# What ``git rev-parse --local-env-vars`` lists: the variables that name a
# repository or its parts.  Git itself clears them before running a command in
# another repository, and a commit hook's environment sets several of them.
_REPOSITORY_VARIABLES = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_CONFIG",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_PARAMETERS",
        "GIT_DIR",
        "GIT_GRAFT_FILE",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_NO_REPLACE_OBJECTS",
        "GIT_OBJECT_DIRECTORY",
        "GIT_PREFIX",
        "GIT_REPLACE_REF_BASE",
        "GIT_SHALLOW_FILE",
        "GIT_WORK_TREE",
    }
)


@final
class RootedGit:
    """Git, confined to the repository rooted at one directory.

    Left alone, git answers for another repository in two ways.  When it does
    not accept a directory as a repository it walks upward to whichever
    checkout encloses it, and when the caller's environment names a repository
    (``GIT_DIR`` and its relatives) it uses that one wherever it runs.  Either
    repository's ignore rules and index say nothing about the directory asked
    about, and its files are not the caller's to edit.  So the walk is stopped
    at the root and those variables are dropped: git finds the repository at
    the root or fails.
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
        return subprocess.run(
            [git, "-C", str(self._root), *args],
            capture_output=True,
            text=True,
            check=False,
            env=self._environment(),
        )

    def _environment(self) -> dict[str, str]:
        """Return the caller's environment with git held to the root."""
        env = {
            name: value
            for name, value in os.environ.items()
            if name not in _REPOSITORY_VARIABLES
        }
        ceilings = (str(self._root.parent), env.get("GIT_CEILING_DIRECTORIES", ""))
        env["GIT_CEILING_DIRECTORIES"] = os.pathsep.join(filter(None, ceilings))
        return env
