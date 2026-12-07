"""Name the repository a git checkout belongs to, from its metadata files."""

from __future__ import annotations

import os
import stat
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from pathlib import Path

# Git metadata files are a few dozen bytes; a bound keeps a hostile file from
# stalling or bloating a hook.
_READ_LIMIT = 4096


@final
class GitLayoutError(ValueError):
    """The checkout's git metadata cannot name its repository.

    The message is a fixed cause, never file content, so it is safe to log.
    """


@final
class GitCheckout:
    """The git metadata of one checkout root, read without running git."""

    __slots__ = ("_root",)

    _root: Path

    def __new__(cls, root: Path) -> Self:
        """Bind the directory that holds ``.git``."""
        self = super().__new__(cls)
        self._root = root
        return self

    def repo_name(self) -> str:
        """Return the repository's name, the same from every linked worktree.

        Raises:
            GitLayoutError: the metadata is unreadable, dangling or not git's.
        """
        name = self._name_of(self._common_dir())
        if not name:
            raise GitLayoutError("repository name empty")
        return name

    def main_checkout(self) -> Path | None:
        """Return the main checkout when this is a linked worktree of it.

        ``None`` for an ordinary checkout (its ``.git`` is a directory, even a
        symlinked one), for a submodule, and for a bare layout
        (``<proj>/.bare``, ``<name>.git``), which has no working tree.

        Raises:
            GitLayoutError: the metadata is unreadable, dangling or not git's.
        """
        dot_git = self._root / ".git"
        if dot_git.is_dir():
            return None
        gitdir, common = self._worktree_dirs(dot_git)
        # Without a commondir file the gitdir is its own common dir: a submodule.
        is_worktree = common != gitdir and common.name == ".git"
        return common.parent if is_worktree else None

    def _worktree_dirs(self, dot_git: Path) -> tuple[Path, Path]:
        """Return the ``(gitdir, common dir)`` a ``.git`` file names."""
        try:
            gitdir = self._linked_gitdir(dot_git)
            return gitdir, self._follow_commondir(gitdir)
        except GitLayoutError:
            raise
        except (OSError, ValueError) as exc:
            raise GitLayoutError("gitdir unreadable") from exc

    @staticmethod
    def _name_of(common: Path) -> str:
        """Return the repo name a git common directory carries."""
        stripped = common.name.removesuffix(".git")
        # ``.git`` strips to nothing and ``.bare`` is unchanged; both name their
        # parent.  ``.project.git`` is a hidden bare repo and keeps its name.
        # A name of nothing or only dots (``..git``) is no name either.
        if stripped.strip(".") and (
            stripped != common.name or not stripped.startswith(".")
        ):
            return stripped
        return common.parent.name

    def _common_dir(self) -> Path:
        dot_git = self._root / ".git"
        try:
            if dot_git.is_dir():
                return dot_git.resolve()
            return self._follow_commondir(self._linked_gitdir(dot_git))
        except GitLayoutError:
            raise
        except (OSError, ValueError) as exc:
            raise GitLayoutError("gitdir unreadable") from exc

    def _linked_gitdir(self, dot_git: Path) -> Path:
        """Return the git directory a ``gitdir:`` file names; it must exist."""
        text = self._read_small(dot_git, "not a gitdir file")
        if not text.startswith("gitdir:"):
            raise GitLayoutError("not a gitdir file")
        pointer = self._pointer(
            text.removeprefix("gitdir:").removeprefix(" "), "gitdir empty"
        )
        gitdir = (self._root / pointer).resolve()
        if not gitdir.is_dir():
            raise GitLayoutError("gitdir missing")
        return gitdir

    def _follow_commondir(self, gitdir: Path) -> Path:
        """Follow a linked worktree's ``commondir`` file; a plain gitdir is its own."""
        marker = gitdir / "commondir"
        # A dangling symlink does not "exist" but is not absent either.
        if not marker.exists() and not marker.is_symlink():
            return gitdir
        text = self._read_small(marker, "commondir unreadable")
        common = (gitdir / self._pointer(text, "commondir empty")).resolve()
        if not common.is_dir():
            raise GitLayoutError("commondir missing")
        return common

    @staticmethod
    def _pointer(text: str, empty_cause: str) -> str:
        """Drop trailing CR and LF as git does; an empty pointer names nothing."""
        pointer = text.rstrip("\r\n")
        if not pointer:
            raise GitLayoutError(empty_cause)
        return pointer

    @staticmethod
    def _read_small(path: Path, cause: str) -> str:
        """Read at most ``_READ_LIMIT`` bytes of a regular file, never a FIFO.

        The file is opened without blocking and its descriptor checked, so a
        pipe put in its place is refused rather than waited on.
        """
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except FileNotFoundError as exc:
            raise GitLayoutError(cause) from exc
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise GitLayoutError(cause)
            handle = os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            return handle.read(_READ_LIMIT).decode("utf-8")
