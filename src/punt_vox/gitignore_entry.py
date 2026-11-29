"""Append missing ignore rules without replacing any host-authored rules."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.atomic_file import AtomicFile
from punt_vox.ignore_text import IgnoreText
from punt_vox.sibling_lock import SiblingLock

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["VoxGitignore"]

_LOCAL_IGNORES = (
    ".punt-labs/**/*.local.*",
    ".punt-labs/local/",
    "CLAUDE.local.md",
    ".claude/settings.local.json",
    ".*.punt-import.lock",
)


@final
class VoxGitignore:
    """Keep vox's local state and locks out of a host repo's changes.

    Add all missing rules under one lock and in one atomic write.  The host is
    the repo's ``.gitignore``, or its ``info/exclude`` for rules that must not
    be committed; both take the same rules under the same discipline.
    """

    __slots__ = ("_file", "_lock")

    _file: AtomicFile
    _lock: SiblingLock

    def __new__(cls, repo: Path) -> Self:
        """Create a writer for *repo*'s ``.gitignore``."""
        self = super().__new__(cls)
        host = repo / ".gitignore"
        self._file = AtomicFile(host)
        self._lock = SiblingLock(
            host, lock_path=repo / ".punt-labs" / "local" / "vox" / "gitignore.lock"
        )
        return self

    @classmethod
    def for_exclude(cls, exclude: Path) -> Self:
        """Create a writer for *exclude*, a repository's ``info/exclude``.

        The lock is the file's own sibling, the name every punt tool takes
        before it rewrites the file.
        """
        self = super().__new__(cls)
        self._file = AtomicFile(exclude)
        self._lock = SiblingLock(exclude)
        return self

    def ensure(self) -> bool:
        """Append missing rules. Return ``True`` if the file changed.

        A missing host is created. Appended lines use the host's first line
        terminator and a missing final terminator is added first, so a rule
        never fuses onto the user's last rule.

        Raises:
            ValueError: If the host is a symlink. Git does not read a symlinked
                ``.gitignore``, and writing through it would edit a file
                outside the repo.
            UnicodeDecodeError: If the host is not UTF-8 text.  The error's
                reason names the file, which the codec's own message omits.
        """
        with self._lock.held():
            if self._file.path.is_symlink():
                msg = (
                    f"{self._file.path} is a symlink; git ignores it, vox won't edit it"
                )
                raise ValueError(msg)
            text = self._read()
            merged = IgnoreText(text).with_rules(_LOCAL_IGNORES)
            if merged == text:
                return False
            self._file.replace(merged)
            return True

    def _read(self) -> str:
        """Return the host's text, naming the host when it cannot be decoded."""
        try:
            return self._file.read()
        except UnicodeDecodeError as exc:
            reason = f"{exc.reason}; {self._file.path} is not valid UTF-8"
            raise UnicodeDecodeError(
                exc.encoding, exc.object, exc.start, exc.end, reason
            ) from exc
