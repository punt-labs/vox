"""Append missing ignore rules without replacing any host-authored rules."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.ignore_text import IgnoreText
from punt_vox.regular_text_file import RegularTextFile
from punt_vox.sibling_lock import SiblingLock

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["VoxGitignore"]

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
class VoxGitignore:
    """Keep vox's local state and locks out of a host repo's changes.

    Add all missing rules under one lock and in one atomic write.  The host is
    the repo's ``.gitignore``, or its ``info/exclude`` for rules that must not
    be committed; both take the same rules under the same discipline.
    """

    __slots__ = ("_file", "_lock", "_rules")

    _file: RegularTextFile
    _lock: SiblingLock
    _rules: tuple[str, ...]

    def __new__(cls, repo: Path) -> Self:
        """Create a writer for *repo*'s ``.gitignore``."""
        self = super().__new__(cls)
        host = repo / ".gitignore"
        self._file = RegularTextFile(host)
        self._lock = SiblingLock(
            host, lock_path=repo / ".punt-labs" / "local" / "vox" / "gitignore.lock"
        )
        self._rules = _LOCAL_IGNORES
        return self

    @classmethod
    def for_exclude(cls, exclude: Path) -> Self:
        """Create a writer for *exclude*, a repository's ``info/exclude``.

        The lock is the file's own sibling, the name every punt tool takes
        before it rewrites the file.
        """
        self = super().__new__(cls)
        self._file = RegularTextFile(exclude)
        self._lock = SiblingLock(exclude)
        self._rules = _LOCAL_IGNORES
        return self

    @classmethod
    def locks_for_exclude(cls, exclude: Path) -> Self:
        """Create a writer that adds only the lock rule to *exclude*.

        A repository that already ignores the personal files needs no more;
        the rest of the baseline would hide files it never meant to.
        """
        self = cls.for_exclude(exclude)
        self._rules = (_LOCK_RULE,)
        return self

    def refuse_unwritable(self) -> None:
        """Raise ``ValueError`` when :meth:`ensure` would refuse; create nothing.

        Enable runs this before it takes the lock, whose directory and file
        would otherwise be the first things a refused host left behind.

        Raises:
            ValueError: The host is a symlink, is not a regular file, or is
                not UTF-8 text, or a directory on the way to the lock is a
                symlink.
        """
        self._refuse_linked_lock()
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
        self._refuse_linked_lock()
        with self._lock.held():
            text = self._file.read()
            merged = IgnoreText(text).with_rules(self._rules)
            if merged == text:
                return False
            self._file.replace(merged)
            return True

    def _refuse_linked_lock(self) -> None:
        """Raise ``ValueError`` if a link would move the lock out of the repo.

        The host's own directory is the base: the repository for a
        ``.gitignore``, and ``info/`` for an exclude whose lock is its sibling.
        """
        self._lock.refuse_links_below(self._file.path.parent)
