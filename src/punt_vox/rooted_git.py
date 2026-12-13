"""Run git against one repository root, never a repository around it."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Self, final

__all__ = ["GitError", "RootedGit"]

# A local question (is this path ignored, is it tracked) is answered in
# milliseconds.  The wait only bounds a git that hangs on a lock or a dead
# network filesystem, so a hook cannot stall its session; it matches the wait
# the worker worktree code gives its own git calls.
_ANSWER_WITHIN_SECONDS = 20

# The variables that name a repository or its parts.  Git itself clears them
# before running a command in another repository, and a commit hook's
# environment sets several of them.  This is what
# ``git rev-parse --local-env-vars`` lists, less the two in _CALLER_CONFIG.
_REPOSITORY_VARIABLES = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_CONFIG",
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

# How git reads a path argument is the asker's choice.  Left in place, the
# caller's setting could make a path match nothing, or match its neighbours.
_PATHSPEC_VARIABLES = frozenset(
    {
        "GIT_GLOB_PATHSPECS",
        "GIT_ICASE_PATHSPECS",
        "GIT_LITERAL_PATHSPECS",
        "GIT_NOGLOB_PATHSPECS",
    }
)


class GitError(ValueError):
    """Git could not answer: it failed, never finished, or is not installed.

    The message names the repository root and carries git's own words, so a
    caller that refuses an operation because of it states the real cause.
    """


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

    Config given through the environment (``GIT_CONFIG_COUNT``,
    ``GIT_CONFIG_PARAMETERS``, which is how ``git -c`` reaches a child) is
    kept, so a ``core.excludesFile`` given that way decides these questions as
    it decides the caller's own git.  Git lists both among its repository
    variables, but neither can select a repository: git reads
    ``core.worktree`` and ``core.bare`` from the repository's own config file
    only.

    A failure is never an answer.  Git exits 1 to say no and anything else
    when it cannot say; only :meth:`says` turns an exit status into a bool,
    and both methods raise :class:`GitError` when git could not answer.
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

    def says(self, *args: str) -> bool:
        """Return git's yes (exit 0) or no (exit 1) to the question *args*.

        Raises:
            GitError: Git exited with any other status, did not finish in
                time, or is not installed.
        """
        done = self._run(args)
        if done.returncode not in (0, 1):
            raise self._failure(args, done.stderr)
        return done.returncode == 0

    def reply(self, *args: str) -> str:
        """Return what git printed when answering yes (exit 0) or no (exit 1).

        Raises:
            GitError: As for :meth:`says`.
        """
        done = self._run(args)
        if done.returncode not in (0, 1):
            raise self._failure(args, done.stderr)
        return done.stdout

    def output(self, *args: str, stdin: str = "") -> str:
        """Return what ``git *args`` printed, with *stdin* given on its input.

        Raises:
            GitError: Git exited non-zero, did not finish in time, or is not
                installed.
        """
        done = self._run(args, stdin) if stdin else self._run(args)
        if done.returncode != 0:
            raise self._failure(args, done.stderr)
        return done.stdout

    def git_path(self, name: str) -> Path:
        """Return where git keeps *name* inside its directory, such as ``info/exclude``.

        Raises:
            GitError: As for :meth:`output`.
        """
        return self._root / self.output("rev-parse", "--git-path", name).strip()

    def _run(
        self, args: tuple[str, ...], stdin: str = ""
    ) -> subprocess.CompletedProcess[str]:
        """Run ``git *args`` in the root with *stdin* on its input."""
        git = shutil.which("git")
        if git is None:
            raise self._failure(args, "git executable not found on PATH")
        try:
            done = subprocess.run(
                [git, "-C", str(self._root), *args],
                capture_output=True,
                check=False,
                env=self._environment(),
                input=os.fsencode(stdin),
                timeout=_ANSWER_WITHIN_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            reason = f"no answer within {_ANSWER_WITHIN_SECONDS} s"
            raise self._failure(args, reason) from exc
        # Git prints paths as the raw bytes the index holds.  os.fsdecode keeps
        # every byte: a name that is not valid in the filesystem encoding stays
        # a distinct string, and a carriage return is never turned into a
        # newline as text mode would, so no tracked name is misread.
        return subprocess.CompletedProcess(
            done.args,
            done.returncode,
            os.fsdecode(done.stdout),
            os.fsdecode(done.stderr),
        )

    def _failure(self, args: tuple[str, ...], reason: str) -> GitError:
        """Build the error for a question git could not answer."""
        detail = reason.strip() or "no message from git"
        # Name the subcommand, not an option given to git ahead of it.
        subcommand = next((arg for arg in args if not arg.startswith("-")), args[0])
        return GitError(f"git {subcommand} failed in {self._root}: {detail}")

    def _environment(self) -> dict[str, str]:
        """Return the caller's environment with git held to the root."""
        env = {
            name: value
            for name, value in os.environ.items()
            if name not in _REPOSITORY_VARIABLES | _PATHSPEC_VARIABLES
        }
        ceilings = (str(self._root.parent), env.get("GIT_CEILING_DIRECTORIES", ""))
        env["GIT_CEILING_DIRECTORIES"] = os.pathsep.join(filter(None, ceilings))
        return env
