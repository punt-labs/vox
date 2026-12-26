"""Append missing ignore rules without replacing any host-authored rules."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.ignore_text import with_ignore_rules
from punt_vox.core.pinned_directory import PinnedDirectory
from punt_vox.core.regular_text_file import RegularTextFile
from punt_vox.core.sibling_lock import SiblingLock

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

__all__ = ["LockSite", "VoxGitignore"]

# The standard's rule for the sibling lock every punt tool takes beside a file.
_LOCK_RULE = ".*.punt-import.lock"
_LOCAL_IGNORES = (
    ".punt-labs/**/*.local.*",
    ".punt-labs/local/",
    "CLAUDE.local.md",
    ".claude/settings.local.json",
    _LOCK_RULE,
)


@final
class LockSite:
    """The directory of a lock: a trusted *root* and the names below it.

    Taking a lock by path would make its directories wherever a link on the way
    leads, and a directory swapped for a link after a check would be entered.
    :meth:`holding` makes and opens each name through its parent's descriptor
    without following a link, and takes the lock inside the last one.
    """

    __slots__ = ("_lock", "_parts", "_root")

    _lock: SiblingLock
    _root: Path
    _parts: tuple[str, ...]

    def __new__(cls, root: Path, lock: SiblingLock) -> Self:
        """Bind *lock* and the trusted *root* above the directory it lives in."""
        self = super().__new__(cls)
        self._lock = lock
        self._root = root
        self._parts = lock.path.parent.relative_to(root).parts
        return self

    @property
    def lock_path(self) -> Path:
        """Return the lock file's path."""
        return self._lock.path

    def refuse_links(self) -> None:
        """Raise ``ValueError`` if a directory from the root down is a symlink.

        Says so before anything is created, naming the link.
        """
        ancestor = self._root
        for part in self._parts:
            ancestor = ancestor / part
            if ancestor.is_symlink():
                msg = (
                    f"refusing to take the lock under {self._root}: {ancestor} "
                    "is a symlink that would put it outside the repository"
                )
                raise ValueError(msg)

    @contextlib.contextmanager
    def holding(self) -> Generator[None]:
        """Hold the lock, opened inside this directory and never by path."""
        with (
            PinnedDirectory.walked(self._root.resolve(), self._parts) as directory,
            self._lock.held(dir_fd=directory.fd),
        ):
            yield


@final
class _Edit:
    """One change :meth:`VoxGitignore.ensure` made, and how to take it back."""

    __slots__ = ("_after", "_before", "_existed", "_file")

    _file: RegularTextFile
    _existed: bool
    _before: str
    _after: str

    def __new__(
        cls, file: RegularTextFile, before: str, after: str, *, existed: bool
    ) -> Self:
        """Record *file*'s text *before* and *after* the change."""
        self = super().__new__(cls)
        self._file = file
        self._existed = existed
        self._before = before
        self._after = after
        return self

    def undo(self) -> None:
        """Put back the text before, while the file still holds the text after.

        A file another writer has edited since holds rules that are not ours
        to take back, so it is left alone.
        """
        if self._file.read() == self._after:
            self._put_back()

    def _put_back(self) -> None:
        """Make the file hold the text before again, or remove the one we made."""
        if self._existed:
            self._file.replace(self._before)
        else:
            self._file.remove()


@final
class VoxGitignore:
    """Keep vox's local state and locks out of a host repo's changes.

    Add all missing rules under one lock and in one atomic write.  The host is
    the repo's ``.gitignore``, or its ``info/exclude`` for rules that must not
    be committed; both take the same rules under the same discipline.
    """

    __slots__ = ("_edit", "_file", "_rules", "_site")

    _file: RegularTextFile
    _site: LockSite
    _rules: tuple[str, ...]
    # None until ensure changes the file: there is nothing to take back.
    _edit: _Edit | None

    def __new__(cls, repo: Path) -> Self:
        """Create a writer for *repo*'s ``.gitignore``."""
        self = super().__new__(cls)
        host = repo / ".gitignore"
        self._file = RegularTextFile(host, repo)
        lock = SiblingLock(
            host, lock_path=repo / ".punt-labs" / "local" / "vox" / "gitignore.lock"
        )
        self._site = LockSite(repo, lock)
        self._rules = _LOCAL_IGNORES
        self._edit = None
        return self

    @classmethod
    def for_exclude(cls, exclude: Path, repo: Path) -> Self:
        """Create a writer for *exclude*, a repository's ``info/exclude``.

        The lock is the file's own sibling, the name every punt tool takes
        before it rewrites the file. When *exclude* lies inside *repo*, the file
        and its lock are reached from *repo* one directory at a time, ``.git``
        and ``info`` included, so neither can be swapped for a link after the
        path was chosen. A git directory elsewhere (a linked worktree) is
        rooted above ``info``.
        """
        self = super().__new__(cls)
        root = repo if exclude.is_relative_to(repo) else exclude.parent.parent
        self._file = RegularTextFile(exclude, root)
        self._site = LockSite(root, SiblingLock(exclude))
        self._rules = _LOCAL_IGNORES
        self._edit = None
        return self

    @classmethod
    def locks_for_exclude(cls, exclude: Path, repo: Path) -> Self:
        """Create a writer that adds only the lock rule to *exclude*.

        A repository that already ignores the personal files needs no more;
        the rest of the baseline would hide files it never meant to.
        """
        self = cls.for_exclude(exclude, repo)
        self._rules = (_LOCK_RULE,)
        return self

    @property
    def lock_path(self) -> Path:
        """Return the lock :meth:`ensure` takes."""
        return self._site.lock_path

    def refuse_unwritable(self) -> None:
        """Raise ``ValueError`` when :meth:`ensure` would refuse; create nothing.

        Enable runs this before it takes the lock, whose directory and file
        would otherwise be the first things a refused host left behind.

        Raises:
            ValueError: The host is a symlink, is not a regular file, or is
                not UTF-8 text, or a directory on the way to the lock is a
                symlink.
        """
        # The host's own directory is the base: the repository for a
        # ``.gitignore``, and ``info/`` for an exclude whose lock is its sibling.
        self._site.refuse_links()
        self._file.read()

    def ensure(self) -> bool:
        """Append missing rules. Return ``True`` if the file changed.

        A missing host is created, with the mode the umask gives a new file.
        Appended lines use the host's first line terminator and a missing
        final terminator is added first, so a rule never fuses onto the user's
        last rule.  The host is created, read and replaced under the lock and
        only as a regular file at its own path.

        Raises:
            ValueError: If the host is a symlink, at any point in the
                operation.  Git does not read a symlinked ``.gitignore``, and
                writing through a link would edit a file outside the repo.
                Likewise when a directory on the way to the lock is a symlink:
                taking the lock would create it wherever the link leads.
            UnicodeDecodeError: If the host is not UTF-8 text.  The error's
                reason names the file, which the codec's own message omits.
        """
        self.refuse_unwritable()
        with self._site.holding():
            existed = self._file.path.exists(follow_symlinks=False)
            text = self._file.read()
            merged = with_ignore_rules(text, self._rules)
            if merged == text:
                return False
            self._file.replace(merged)
            self._edit = _Edit(self._file, text, merged, existed=existed)
            return True

    def withdraw(self) -> None:
        """Undo the last :meth:`ensure`, unless the file changed after it.

        A caller that refuses after adding rules uses this so the refusal
        leaves the host as it found it.
        """
        if self._edit is not None:
            with self._site.holding():
                self._edit.undo()
        self._edit = None
